# PDF Text Extractor

A small local web app that converts a PDF into a clean text file. Pages with a text layer are read directly. Scanned or image-only pages are read using OCR. Programming code is detected and kept separate from the surrounding text.

The interface is built with Gradio and styled after the GOV.UK Design System. Everything runs on your own computer, on the CPU, with no GPU required.

## Features

- Upload a PDF in the browser and download the result as a `.txt` file
- Automatic choice per page between the embedded text layer (instant) and OCR (slower)
- Code detection using regular expressions, with the language guessed (Python, Java, JavaScript, C/C++)
- Code is wrapped in Markdown-style fences and indentation is restored
- Live progress bar and a preview that fills in page by page
- Plain, accessible interface with no emojis and no external CSS or fonts

## Requirements

- Windows 11 (also works on macOS and Linux)
- Python 3.9 or newer
- An internet connection for the first install, and possibly for the first OCR run (see Offline use)

## Installation

Open PowerShell in the folder that contains `main.py`.

Optional but recommended, create and activate a virtual environment:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

Install the dependencies:

```powershell
pip install gradio pymupdf rapidocr onnxruntime
```

If PowerShell blocks the activation script, run this once and try again:

```powershell
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
```

## Running

```powershell
python main.py
```

The app starts a local server and opens your browser at `http://127.0.0.1:7860`. To stop it, press `Ctrl+C` in the terminal.

## Usage

1. Upload a PDF using the file box.
2. Choose any options (see below).
3. Select **Extract text**.
4. Watch the progress bar. The preview fills in as each page completes.
5. When the confirmation panel appears, download the text file from the page.

## Options

| Option | Default | What it does |
|---|---|---|
| Use OCR on every page | Off | Ignores the embedded text layer and runs OCR on every page. Use this when a page has some real text but its code or content is a screenshot. |
| OCR quality | Standard | Standard renders pages at 2x zoom (faster). High renders at 3x zoom (slower, more accurate for small text). Only affects pages read using OCR. |
| Code indentation | 4 spaces | Indentation in detected code is rounded to a multiple of this value. Use 2 spaces if your source code uses 2-space indents. |

## Output

For each PDF, the app creates a folder named after the file, in the directory you launched the script from, and writes a text file inside it:

```
<launch folder>/
    main.py
    MyDocument/
        MyDocument.txt
```

Running the app again on a PDF with the same name overwrites the existing text file.

Each page starts with a heading, followed by its text. Code is fenced and tagged with the detected language:

````text
----- PAGE 1 -----
Introduction to loops

The following example prints the numbers 0 to 2.

```python
for i in range(3):
    print(i)
```

----- PAGE 2 -----
...
````

## How it works

1. **Page check.** PyMuPDF reads each page. If it has at least 30 embedded characters, the text layer is used. Otherwise the page is treated as scanned.
2. **OCR.** Scanned pages are rendered to an image and passed to RapidOCR (ONNX Runtime). The detected text boxes are grouped into rows using their coordinates, which restores line breaks and indentation.
3. **Code detection.** Each line is classified as strong code, weak code, text or blank using regular expressions. Short unrecognised lines between code lines are pulled into the code block, and isolated weak matches are left as normal text to avoid false positives.
4. **Formatting.** Code blocks are fenced, the language is guessed from keyword scoring, and indentation is normalised.

## Project structure

| File | Purpose |
|---|---|
| `main.py` | The whole application: extraction logic, GOV.UK styling and Gradio interface |
| `README.md` | This file |

## Configuration

Settings you may want to change are in `main.py`:

| Setting | Location | Purpose |
|---|---|---|
| `MIN_TEXT_CHARS` | Top of the file | Minimum embedded characters for a page to skip OCR |
| `STRONG`, `WEAK` | Code detection section | Regular expressions that decide what counts as code |
| `LANG_RULES` | Code detection section | Patterns used to guess the code language |
| `demo.launch(...)` | Bottom of the file | Host, port and browser behaviour, for example `server_port=8080` or `inbrowser=False` |

## Offline use

The app itself needs no internet connection once installed, and your PDF is never sent to an external service. However, newer versions of the `rapidocr` package download their OCR models the first time OCR is used, and cache them afterwards. Pages that have a text layer never need these models.

To avoid any download, install the older package, which bundles its models inside the wheel:

```powershell
pip install gradio pymupdf rapidocr_onnxruntime onnxruntime
```

`main.py` detects and uses whichever of the two packages is installed.

## Troubleshooting

**"Missing libraries" message on start.**
Run the install command again, inside the same virtual environment you use to run `main.py`.

**The page looks unstyled or spacing is off.**
Gradio's internal markup changes between versions. Update the CSS in `main.py` for your version, or check your version with `pip show gradio`.

**Port 7860 is already in use.**
Close the other Gradio app, or set a different port in `demo.launch(...)`, for example `server_port=7861`.

**OCR is slow.**
OCR on a CPU takes a few seconds per page. Pages with a text layer are much faster. Keep OCR quality on Standard unless small text is being misread.

**Text is misread or characters are missing.**
Set OCR quality to High. If the source scan is low resolution, results are limited by the image quality.

**Code is not detected, or normal text is detected as code.**
Detection is heuristic. Adjust the `STRONG` and `WEAK` patterns in `main.py`. Code that is a screenshot on a page with real text needs the option "Use OCR on every page".

**"This PDF is password protected."**
Remove the password with a PDF tool, then upload the file again.

## Limitations

- Code indentation is estimated from positions on the page, so it is approximate, especially for OCR output.
- Multi-column layouts and tables are read line by line and may not keep their structure.
- The default OCR models are intended for English and Chinese text.
- Language guessing covers Python, Java, JavaScript and C/C++ only. Other languages are fenced without a tag.

## Credits

- [PyMuPDF](https://pymupdf.readthedocs.io/) for PDF reading and page rendering
- [RapidOCR](https://github.com/RapidAI/RapidOCR) and [ONNX Runtime](https://onnxruntime.ai/) for OCR
- [Gradio](https://www.gradio.app/) for the web interface
- Styling follows the [GOV.UK Design System](https://design-system.service.gov.uk/). The GDS Transport font and Crown logo are restricted to official GOV.UK services, so this app uses Arial and no logo.
