import os
import io
import base64
import json
import re
import fitz  # PyMuPDF
from PIL import Image
import streamlit as st
import boto3


def load_env_file(path: str = ".env") -> None:
    """Populate os.environ with entries from a local .env if they're missing."""
    if not os.path.exists(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for raw_line in fh:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                if key and key not in os.environ:
                    os.environ[key] = value.strip()
    except Exception as exc:
        st.warning(f"Could not load .env: {exc}")


load_env_file()

# -------- Config ----------
DEFAULT_MODEL = os.getenv("MODEL_ID", "eu.anthropic.claude-3-7-sonnet-20250219-v1:0")
AWS_REGION = os.getenv("AWS_REGION", "eu-west-1")

SYSTEM_PROMPT = """You are a diagram-to-Mermaid converter.
Rules:
- Output ONLY a Mermaid code block, no prose, no backticks.
- Prefer flowchart TD unless the diagram clearly matches sequence/class/state.
- Do not invent nodes or edges that are not visually present.
- Keep node text concise; preserve decision diamonds as { } conditions.
- Use ASCII labels and directional arrows.
- For multi-line text in nodes, use <br> (not <br/>) for line breaks.
- Do not use empty edge labels like |""| - omit the label entirely if empty.
- For style colors, use hex format like #ffffff, not color names like white.
- CRITICAL: Each node ID (A, B, C, etc.) can only be defined ONCE with a label.
- If a node is already defined (e.g., "E[number]" in "C --> E[number]"), do NOT redefine it later.
- When referencing an already-defined node, use just the node ID without a label (e.g., "E --> H" not "E[label] --> H").
"""

USER_PROMPT = """Convert this diagram image into Mermaid.
If it’s a flowchart, use: flowchart TD
Return only Mermaid, no markdown fences or explanations.
"""

# -------- Helpers ----------
def init_logs():
    if "logs" not in st.session_state:
        st.session_state["logs"] = []


def add_log(message: str):
    init_logs()
    st.session_state["logs"].append(message)
    st.session_state["logs"] = st.session_state["logs"][-50:]


def sanitize_mermaid(code: str, logger=None) -> str:
    """Fix common Mermaid syntax issues."""
    if not code:
        return code
    
    original_code = code
    if logger:
        logger(f"[SANITIZE] Starting sanitization. Original length: {len(code)} chars")
    
    # Replace \n inside node labels [text\nmore] -> [text<br>more]
    def fix_node_label(match):
        label_content = match.group(1)
        # Replace \n with <br> inside the label
        label_content = label_content.replace('\\n', '<br>')
        # Normalize <br/> to <br> for consistency
        label_content = label_content.replace('<br/>', '<br>')
        # Fix common issues: remove trailing dash before <br> (e.g., "text -<br>" -> "text<br>")
        label_content = re.sub(r'\s+-\s*<br>', '<br>', label_content)
        label_content = re.sub(r'\s+-<br>', '<br>', label_content)
        # Fix parentheses in node labels - Mermaid has issues with parentheses
        # Instead of HTML entities, use quotes around the label if it contains parentheses
        # This is more reliable across different Mermaid versions
        label_content = label_content.strip()
        
        # Check if label contains parentheses or other special characters
        has_parentheses = '(' in label_content or ')' in label_content
        has_special = ':' in label_content or ';' in label_content
        
        # If it has parentheses or special chars, wrap in quotes
        if has_parentheses or has_special:
            # Escape quotes in the content if any
            label_content = label_content.replace('"', '&quot;')
            return f'["{label_content}"]'
        else:
            return f'[{label_content}]'
    
    # Find all node labels [content] and fix newlines inside them
    code = re.sub(r'\[([^\]]*)\]', fix_node_label, code)
    if logger:
        logger(f"[SANITIZE] Fixed node labels with <br> tags")
    
    # Remove empty edge labels like |""| or |''| -> just use -->
    before_empty = code
    code = re.sub(r'\|""\||\|''\|', '', code)
    code = re.sub(r'\|["\']+["\']+\|', '', code)  # Handle any empty quotes
    if before_empty != code and logger:
        logger(f"[SANITIZE] Removed empty edge labels")
    
    # Fix style syntax - ensure proper hex color format
    # Replace fill:white with fill:#ffffff (proper hex color)
    code = re.sub(r'fill:white\b', 'fill:#ffffff', code)
    code = re.sub(r'fill:black\b', 'fill:#000000', code)
    
    # Fix style syntax with multiple properties - ensure proper comma spacing
    # Pattern: fill:#color,stroke:#color -> fill:#color,stroke:#color (with proper spacing)
    code = re.sub(r'(fill:[^,\s]+)(,)(stroke:[^,\s]+)', r'\1,\3', code)
    
    # Fix edge label spacing - remove spaces around edge labels
    # Pattern: --> |1| or --> |1|  -> -->|1|
    code = re.sub(r'-->\s*\|([^|]+)\|\s*', r'-->|\1|', code)
    if logger:
        logger(f"[SANITIZE] Fixed edge label spacing")
    
    # Fix triple dashes (---) to double dashes (-->) for flowcharts
    # Mermaid supports --- for non-directed edges, but flowcharts typically use -->
    # Convert all --- to --> for consistency
    before_triple = code
    code = re.sub(r'---+', '-->', code)
    if before_triple != code and logger:
        logger(f"[SANITIZE] Converted triple dashes (---) to arrows (-->)")
    
    # Remove multiple consecutive spaces (but preserve intentional spacing)
    # Replace multiple spaces with single space, but not in node labels
    lines = code.split('\n')
    cleaned_lines = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        # Collapse multiple spaces to single space (simple approach)
        # This is safer than trying to preserve bracket content
        line = re.sub(r' {2,}', ' ', line)
        cleaned_lines.append(line)
    code = '\n'.join(cleaned_lines)
    if logger:
        logger(f"[SANITIZE] Cleaned up multiple spaces")
    
    # Ensure proper spacing around arrows (some versions are picky)
    # But don't add spaces if there's already an edge label
    code = re.sub(r'-->(?!\|)(?=[A-Z])', '--> ', code)  # Add space after --> if followed by letter and no edge label
    
    # Remove duplicate node definitions and fix redefinitions
    lines_final = code.split('\n')
    result_lines = []
    fixed_nodes = []
    
    for i, line in enumerate(lines_final):
        original_line = line.strip()
        if not original_line:
            continue
        
        if original_line.startswith('style'):
            result_lines.append(original_line)
            continue
        
        # Check if line starts with node definition that's a redefinition
        # Pattern: E[label] --> or E[label] ---
        node_start_redef = re.match(r'^([A-Z])\[[^\]]+\]\s*(?:-->|--||---)', original_line)
        if node_start_redef:
            node_id = node_start_redef.group(1)
            # Check all previous lines to see if this node was already defined
            already_defined = False
            defining_line = None
            for j, prev_line in enumerate(lines_final[:i]):
                prev_line = prev_line.strip()
                if prev_line and not prev_line.startswith('style'):
                    # Check if this node is defined in previous line
                    prev_node_ids = re.findall(r'([A-Z])\[[^\]]+\]', prev_line)
                    if node_id in prev_node_ids:
                        already_defined = True
                        defining_line = j + 1
                        break
            
            if already_defined:
                # Convert redefinition to reference: "E[label] --> H" becomes "E --> H"
                line = re.sub(r'^([A-Z])\[[^\]]+\]', r'\1', original_line)
                fixed_nodes.append(f"Node {node_id}: removed redefinition (first defined at line {defining_line})")
        
        result_lines.append(line)
    
    result = '\n'.join(result_lines)
    
    if fixed_nodes and logger:
        for fix in fixed_nodes:
            logger(f"[SANITIZE] {fix}")
    
    # Fix style syntax - ensure proper spacing after commas (but remove spaces if they exist)
    # Mermaid doesn't like spaces after commas in style definitions
    # Pattern: style X fill:#color, stroke:#color -> style X fill:#color,stroke:#color
    result = re.sub(r'(style\s+\w+\s+[^,]+),\s+', r'\1,', result)
    
    # Additional validation and fixes
    # Check for potential issues
    issues_found = []
    
    # Check for duplicate node definitions at start of lines
    lines_check = result.split('\n')
    seen_node_defs = {}
    for i, line in enumerate(lines_check, 1):
        line_stripped = line.strip()
        if not line_stripped or line_stripped.startswith('style'):
            continue
        # Check for node definitions at start of line
        node_match = re.match(r'^([A-Z])\[[^\]]+\]', line_stripped)
        if node_match:
            node_id = node_match.group(1)
            if node_id in seen_node_defs:
                issues_found.append(f"Line {i}: Node {node_id} redefined (first at line {seen_node_defs[node_id]})")
            else:
                seen_node_defs[node_id] = i
    
    # Check for style syntax issues - Mermaid v10 doesn't support 'color:' property
    # Remove 'color:' property as it's not valid in Mermaid flowcharts
    # Text color is typically controlled via fill color or CSS
    lines_result = result.split('\n')
    fixed_lines = []
    for i, line in enumerate(lines_result, 1):
        if line.strip().startswith('style') and 'color:' in line:
            # Remove color: property from style lines
            # Pattern: style X fill:#color, color:#textcolor -> style X fill:#color
            line = re.sub(r',\s*color:[^,\s]+', '', line)
            if logger:
                logger(f"[SANITIZE] Removed 'color:' property from style at line {i} (not supported in Mermaid)")
        fixed_lines.append(line)
    result = '\n'.join(fixed_lines)
    
    if issues_found and logger:
        logger(f"[SANITIZE] WARNING: Found {len(issues_found)} potential issues:")
        for issue in issues_found:
            logger(f"[SANITIZE]   - {issue}")
    
    if logger:
        logger(f"[SANITIZE] Completed. Final length: {len(result)} chars")
        if original_code != result:
            logger(f"[SANITIZE] Code was modified during sanitization")
        else:
            logger(f"[SANITIZE] No modifications needed")
    
    return result

def render_mermaid(code: str, height: int = 800, logger=None):
    # Render Mermaid via an HTML block (no external component dependencies)
    # Use a specific stable version - try latest stable
    mermaid_js = "https://cdn.jsdelivr.net/npm/mermaid@10.6.1/dist/mermaid.min.js"
    
    if logger:
        logger(f"[RENDER] Rendering Mermaid diagram ({len(code)} chars)")
    
    # Don't escape the code - Mermaid needs raw HTML to parse it correctly
    # The code is already sanitized, so it should be safe
    
    # HTML entities in node labels might cause issues - let's try converting them back
    # or using a different approach. Actually, Mermaid should handle HTML entities
    # but we need to make sure they're not being double-encoded
    
    # Escape the code properly for HTML - but keep HTML entities as-is
    # We need to escape < and > but not the HTML entities
    import html
    # Don't escape HTML entities - they're already correct
    # Just ensure the code is safe for HTML
    escaped_code = code.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    # But we need the HTML entities to work, so let's NOT escape them
    # Actually, let's not escape at all - Streamlit should handle it
    # But we need to make sure HTML entities are preserved
    
    html_content = f"""
    <script src="{mermaid_js}" onload="initMermaid()"></script>
    <div id="mmd-container" style="width: 100%; min-height: {height}px;">
      <div id="mmd" class="mermaid" style="min-height: {height}px;">
{code}
      </div>
      <div id="mermaid-error" style="display: none; color: red; padding: 10px; border: 1px solid red; margin-top: 10px; background-color: #ffeeee;"></div>
    </div>
    <script>
      function showError(message) {{
        const errorDiv = document.getElementById('mermaid-error');
        if (errorDiv) {{
          errorDiv.style.display = 'block';
          errorDiv.innerHTML = '<strong>Mermaid Error:</strong><br>' + message.replace(/\\n/g, '<br>');
        }}
        console.error('Mermaid Error:', message);
      }}
      
      function initMermaid() {{
        if (!window.mermaid) {{
          showError('Mermaid library failed to load');
          return;
        }}
        
        try {{
          // Initialize Mermaid
          window.mermaid.initialize({{ 
            startOnLoad: false,
            securityLevel: "loose",
            theme: "default",
            flowchart: {{
              htmlLabels: true,
              useMaxWidth: true,
              curve: 'basis',
              padding: 10
            }},
            logLevel: 'error'
          }});
          
          const mermaidDiv = document.getElementById('mmd');
          if (!mermaidDiv) {{
            showError('Mermaid div not found');
            return;
          }}
          
          // Get the text content - this preserves HTML entities correctly
          const mermaidText = mermaidDiv.textContent || mermaidDiv.innerText;
          console.log('Rendering Mermaid text:', mermaidText.substring(0, 200));
          
          // Use the simplest rendering method - init
          try {{
            const result = window.mermaid.init(undefined, [mermaidDiv]);
            console.log('Mermaid init completed, result:', result);
            
            // If init returns nothing, try run
            if (!result || result.length === 0) {{
              console.log('Trying mermaid.run...');
              window.mermaid.run({{ nodes: [mermaidDiv] }});
            }}
          }} catch (initError) {{
            console.error('Mermaid init error:', initError);
            showError('Init Error: ' + initError.message + '\\n\\n' + (initError.str || initError.toString()));
            
            // Try render as fallback
            if (window.mermaid.render) {{
              console.log('Trying mermaid.render as fallback...');
              const diagramId = 'mermaid-' + Date.now();
              window.mermaid.render(diagramId, mermaidText)
                .then(function(result) {{
                  console.log('Mermaid render successful');
                  mermaidDiv.innerHTML = result.svg;
                }})
                .catch(function(error) {{
                  console.error('Mermaid render also failed:', error);
                  showError('Both init and render failed:\\n' + initError.message + '\\n' + error.message);
                }});
            }}
          }}
          
        }} catch (e) {{
          showError('Initialization Error: ' + e.message + '\\n\\n' + (e.stack || ''));
          console.error('Mermaid initialization error:', e);
        }}
      }}
      
      // If script already loaded, initialize immediately
      if (window.mermaid) {{
        initMermaid();
      }}
      
      // Listen for errors
      window.addEventListener('error', function(e) {{
        if (e.message && (e.message.includes('mermaid') || e.message.includes('syntax'))) {{
          showError('Rendering Error: ' + e.message);
        }}
      }}, true);
    </script>
    """
    st.components.v1.html(html_content, height=height, scrolling=True)

def pil_to_bytes(img: Image.Image, fmt="PNG") -> bytes:
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()

def guess_format_from_image(img: Image.Image) -> str:
    # Claude: expects "png" or "jpeg"
    fmt = (img.format or "PNG").upper()
    if fmt.startswith("JPG") or fmt.startswith("JPEG"):
        return "jpeg"
    return "png"

def call_bedrock_vision(
    image_bytes: bytes,
    image_format: str,
    model_id: str = DEFAULT_MODEL,
    region: str = AWS_REGION,
    logger=None,
) -> str:
    """Invoke Bedrock Claude Sonnet under the Messages API using the provided image."""
    bedrock = boto3.client('bedrock-runtime')
    encoded_image = base64.b64encode(image_bytes).decode("utf-8")
    
    payload = {
        "anthropic_version": "bedrock-2023-05-31",
        "system": SYSTEM_PROMPT,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": USER_PROMPT},
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": f"image/{image_format}",
                            "data": encoded_image,
                        },
                    },
                ],
            }
        ],
        "max_tokens": 2048,
        "temperature": 0,
    }

    try:
        response = bedrock.invoke_model(
            modelId=model_id,
            contentType="application/json",
            accept="application/json",
            body=json.dumps(payload)
        )
        response_body = response["body"].read().decode("utf-8")
        result = json.loads(response_body)
        parts = result.get("content", [])
        text = "".join(p.get("text", "") for p in parts if "text" in p).strip()
        return text.strip("`").strip()
    except Exception as e:
        if logger:
            logger(f"Error: {str(e)}")
        raise

def pdf_page_to_image(pdf_bytes: bytes, page_index: int, zoom: float = 2.0) -> Image.Image:
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    page = doc.load_page(page_index)
    mat = fitz.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=mat, alpha=False)
    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    doc.close()
    return img

# -------- UI ----------
st.set_page_config(page_title="Diagram → Mermaid PoC", page_icon="🧭", layout="centered")
st.title("Diagram → Mermaid PoC (Streamlit)")
st.caption("Upload an image (PNG/JPG) or a PDF. The diagram will be converted to Mermaid using Bedrock.")

with st.sidebar:
    st.markdown("### Config")
    model_id = st.text_input("Model ID (Bedrock)", value=DEFAULT_MODEL, help="e.g. anthropic.claude-3-7-sonnet-20250219-v1:0")
    region = st.text_input("AWS Region", value=AWS_REGION)
    st.info("Make sure you have AWS credentials configured (profile/environment variables).")
    if st.button("Clear logs"):
        st.session_state["logs"] = []

# Keep selected image between reruns so buttons work
if "selected_image" not in st.session_state:
    st.session_state["selected_image"] = None
if "source_label" not in st.session_state:
    st.session_state["source_label"] = ""
if "last_file_id" not in st.session_state:
    st.session_state["last_file_id"] = None
init_logs()

file = st.file_uploader("Upload a file (PNG/JPG or PDF)", type=["png","jpg","jpeg","pdf"])

selected_image = None
source_label = ""

if file:
    file_id = getattr(file, "id", None)
    if file_id != st.session_state["last_file_id"]:
        # New file, clear previous selection
        st.session_state["selected_image"] = None
        st.session_state["source_label"] = ""
        st.session_state["last_file_id"] = file_id
        add_log(f"New file loaded: {file.name}")

    if file.type == "application/pdf" or file.name.lower().endswith(".pdf"):
        # Show page selector
        file.seek(0)
        pdf_bytes = file.read()
        try:
            doc = fitz.open(stream=pdf_bytes, filetype="pdf")
            num_pages = doc.page_count
            doc.close()
        except Exception as e:
            st.error(f"Could not open PDF: {e}")
            st.stop()

        page_idx = st.number_input("PDF Page", min_value=1, max_value=num_pages, value=1, step=1)
        if st.button("Show page preview"):
            img = pdf_page_to_image(pdf_bytes, page_idx-1, zoom=2.0)
            st.session_state["selected_image"] = img
            st.session_state["source_label"] = f"PDF page {page_idx}"
            add_log(f"PDF page selected: {page_idx}")
    else:
        # Direct image
        try:
            file.seek(0)
            img = Image.open(file).convert("RGB")
            st.session_state["selected_image"] = img
            st.session_state["source_label"] = file.name
            add_log(f"Image ready to convert: {file.name}")
        except Exception as e:
            st.error(f"Could not open image: {e}")
            add_log(f"Error reading image: {e}")

selected_image = st.session_state.get("selected_image")
source_label = st.session_state.get("source_label", "")

if selected_image:
    st.image(selected_image, caption=source_label, use_column_width=True)

st.divider()

if selected_image:
    col1, col2 = st.columns(2)
    with col1:
        do_convert = st.button("🔄 Convert to Mermaid")
    with col2:
        download_png = st.download_button(
            "⬇️ Download used image",
            data=pil_to_bytes(selected_image, "PNG"),
            file_name="diagram.png",
            mime="image/png"
        )

    if do_convert:
        st.info("Invoking Bedrock Vision…")
        try:
            img_bytes = pil_to_bytes(selected_image, "PNG")
            fmt = "png"  # keep PNG always for consistency
            mermaid = call_bedrock_vision(
                img_bytes,
                fmt,
                model_id=model_id or DEFAULT_MODEL,
                region=region or AWS_REGION,
                logger=add_log,
            )

            if not any(k in mermaid for k in ["flowchart", "sequenceDiagram", "classDiagram", "stateDiagram"]):
                st.warning("Model did not return recognizable Mermaid. Showing raw output.")
                add_log("Response without recognizable Mermaid.")
            
            # Log original code
            add_log(f"[ORIGINAL] Mermaid code received ({len(mermaid)} chars)")
            add_log(f"[ORIGINAL] First 200 chars: {mermaid[:200]}")
            
            # Sanitize Mermaid code to fix syntax issues
            mermaid_clean = sanitize_mermaid(mermaid, logger=add_log) if mermaid else ""
            
            # Log sanitized code
            add_log(f"[SANITIZED] Mermaid code after sanitization ({len(mermaid_clean)} chars)")
            
            # Show both versions
            with st.expander("📋 Original Code (unsanitized)", expanded=False):
                st.code(mermaid or "(empty)", language="markdown")
            
            st.subheader("Generated Mermaid (sanitized)")
            st.code(mermaid_clean or "(empty)", language="markdown")

            st.subheader("Render")
            render_mermaid(mermaid_clean or "flowchart TD\n  A[No output]-->B[Review]", logger=add_log)

            st.download_button(
                "💾 Download .mmd",
                data=(mermaid_clean or "").encode("utf-8"),
                file_name="diagram.mmd",
                mime="text/plain; charset=utf-8"
            )
            add_log("Conversion completed.")
        except Exception as e:
            st.error(f"Error converting: {e}")
            add_log(f"Error converting: {e}")
else:
    st.info("Upload an image or PDF and select a page to continue.")

with st.expander("Logs", expanded=False):
    logs = st.session_state.get("logs", [])
    if logs:
        st.code("\n".join(logs), language="text")
    else:
        st.caption("No events recorded yet.")
