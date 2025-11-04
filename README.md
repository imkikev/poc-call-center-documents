# Diagram to Mermaid Converter

A Streamlit-based proof of concept application that converts diagram images (PNG, JPG) or PDF pages into Mermaid flowchart code using AWS Bedrock's Claude Sonnet vision model.

## Features

- 📸 **Image Upload**: Upload PNG or JPG images directly
- 📄 **PDF Support**: Extract and convert specific pages from PDF documents
- 🧭 **Mermaid Generation**: Automatically generates Mermaid flowchart code from diagrams
- 🔧 **Advanced Syntax Fixing**: Automatically sanitizes and fixes common Mermaid syntax errors:
  - Duplicate node definitions
  - Triple dashes converted to arrows
  - Empty edge labels removed
  - Parentheses handled with quoted labels
  - Style syntax corrections
  - Special character handling
- 👁️ **Live Preview**: Renders the generated Mermaid diagram in real-time with enhanced error handling
- 💾 **Export**: Download the generated Mermaid code as `.mmd` files
- 📊 **Detailed Logging**: View comprehensive logs showing what was fixed during sanitization
- 🔍 **Code Comparison**: View both original and sanitized code side-by-side

## Requirements

- Python 3.8+
- AWS Account with Bedrock access
- AWS credentials configured (via environment variables or AWS CLI profile)

## Installation

1. Clone the repository:
```bash
git clone <repository-url>
cd poc-call-center-documents
```

2. Install dependencies:
```bash
pip install -r requirements.txt
```

3. Configure AWS credentials (choose one method):

   **Option A: Environment Variables**
   ```bash
   export AWS_ACCESS_KEY_ID=your_access_key
   export AWS_SECRET_ACCESS_KEY=your_secret_key
   export AWS_DEFAULT_REGION=eu-west-1
   ```

   **Option B: AWS CLI Profile**
   ```bash
   aws configure --profile your-profile
   ```

   **Option C: .env file** (optional)
   Create a `.env` file in the project root:
   ```
   MODEL_ID=eu.anthropic.claude-3-7-sonnet-20250219-v1:0
   AWS_REGION=eu-west-1
   ```

## Usage

1. Start the Streamlit application:
```bash
streamlit run app.py
```

2. Open your browser and navigate to the URL shown (typically `http://localhost:8501`)

3. Upload an image or PDF:
   - Click "Sube un archivo (PNG/JPG o PDF)"
   - Select an image file or PDF document
   - For PDFs, select the page number you want to convert

4. Preview the image (for PDFs, click "Mostrar vista previa de la página")

5. Click "🔄 Convertir a Mermaid" to generate the Mermaid code

6. View the generated code and rendered diagram

7. Download the Mermaid code using the "💾 Descargar .mmd" button

## Configuration

The application can be configured via:

- **Environment Variables**: `MODEL_ID` and `AWS_REGION`
- **Sidebar Settings**: Model ID and AWS Region can be changed in the UI
- **Default Values**:
  - Model: `eu.anthropic.claude-3-7-sonnet-20250219-v1:0`
  - Region: `eu-west-1`

## How It Works

1. **Image Processing**: The app accepts PNG/JPG images or extracts pages from PDFs using PyMuPDF
2. **Vision API**: Images are base64-encoded and sent to AWS Bedrock's Claude Sonnet model via the Messages API using a simple connection pattern (similar to Lambda functions)
3. **Code Generation**: Claude analyzes the diagram and generates Mermaid flowchart code
4. **Sanitization**: The generated code is automatically sanitized to fix common syntax issues:
   - Converts `\n` to `<br>` for line breaks in node labels
   - Removes empty edge labels (e.g., `|""|`)
   - Converts triple dashes (`---`) to arrows (`-->`)
   - Fixes duplicate node definitions (removes redefinitions)
   - Converts color names to hex format (e.g., `white` → `#ffffff`)
   - Removes unsupported `color:` property from styles
   - Fixes spacing around arrows and edge labels
   - Handles parentheses in node labels by using quoted labels (e.g., `["Text (with parens)"]`)
   - Removes spaces after commas in style definitions
   - Handles special characters like colons and accents
5. **Rendering**: The Mermaid code is rendered using Mermaid.js v10.6.1 with enhanced error handling
6. **Logging**: Detailed logs show what was fixed during sanitization for debugging

## Project Structure

```
poc-call-center-documents/
├── app.py              # Main Streamlit application
├── requirements.txt    # Python dependencies
├── README.md          # This file
└── .env               # Optional environment configuration (not in repo)
```

## Dependencies

- `streamlit==1.39.0` - Web framework for the UI
- `boto3==1.34.158` - AWS SDK for Bedrock API calls
- `pillow==10.4.0` - Image processing
- `pymupdf==1.24.9` - PDF processing and page extraction

## AWS Bedrock Setup

Before using this application, ensure:

1. **Bedrock Access**: Your AWS account has access to Bedrock
2. **Model Access**: The Claude Sonnet model is available in your region
3. **IAM Permissions**: Your AWS credentials have permission to invoke Bedrock models:
   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Effect": "Allow",
         "Action": [
           "bedrock:InvokeModel"
         ],
         "Resource": "arn:aws:bedrock:*:*:model/*"
       }
     ]
   }
   ```

## Troubleshooting

### Authentication Errors
- Verify AWS credentials are configured correctly
- Check that the AWS region matches where Bedrock is available
- Ensure IAM permissions are set correctly

### Mermaid Syntax Errors
- The app includes comprehensive automatic sanitization that fixes most common issues:
  - Duplicate node definitions
  - Triple dashes (`---`)
  - Empty edge labels
  - Parentheses in node labels
  - Style syntax issues
- If errors persist:
  - Check the logs section to see what was fixed
  - View both original and sanitized code in the UI
  - Check the browser console (F12) for detailed error messages
  - Ensure the original diagram is clear and well-structured

### PDF Processing Issues
- Ensure the PDF is not password-protected
- Try extracting the page as an image first
- Check that PyMuPDF can read the PDF format

### Rendering Issues
- Check the browser console for JavaScript errors
- Verify internet connection (Mermaid.js is loaded from CDN)
- Try refreshing the page
- Check the error message displayed in the UI if rendering fails

## Limitations

- Best results with clear, well-structured flowcharts
- Complex diagrams may require manual editing
- PDF processing is limited to one page at a time
- Mermaid code generation quality depends on image clarity
- Very large diagrams may need increased height parameter in the render function

## Technical Details

### Sanitization Function

The app includes a comprehensive `sanitize_mermaid()` function that automatically fixes:

- **Node Label Issues**: Converts newlines to `<br>`, handles special characters
- **Duplicate Definitions**: Removes duplicate node definitions (e.g., `E[913333234] --> H` becomes `E --> H` if E was already defined)
- **Edge Label Spacing**: Removes spaces around edge labels (`--> |1|` → `-->|1|`)
- **Triple Dashes**: Converts `---` to `-->` for flowcharts
- **Parentheses**: Uses quoted labels for nodes with parentheses: `["Text (with parens)"]`
- **Style Syntax**: Removes spaces after commas, removes unsupported `color:` property
- **Special Characters**: Properly handles colons, accents, and other special characters

### Connection Method

The app uses a simple, Lambda-style connection pattern to AWS Bedrock:
- Direct `boto3.client('bedrock-runtime')` initialization
- Simple `invoke_model()` call with JSON payload
- Clean error handling with try-except blocks

## License

This is a proof of concept project. Use at your own discretion.

## Contributing

This is a POC project. For improvements or bug fixes, please open an issue or submit a pull request.

