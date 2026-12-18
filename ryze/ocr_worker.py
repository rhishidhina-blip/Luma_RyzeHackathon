"""Isolated native document parsing, with optional local PaddleOCR."""
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile
import json
import os
import sys

MAX_PIXELS = 20_000_000
MAX_TEXT = 500_000
MAX_REGIONS = 100
RECOGNIZERS = {
    "en": "en", "es": "latin", "ta": "ta", "ar": "arabic", "uk": "eslav",
}


def block(reference, text, method="native", warning=None):
    return {"reference": reference, "text": text.strip(), "method": method, "warning": warning}


class OCR:
    def __init__(self, locale):
        self.locale = locale
        self.engine = None
        self.regions = 0

    def _load(self):
        from paddleocr import PaddleOCR

        root = Path(os.environ.get("RYZE_OCR_MODELS", "~/ryze-models/ocr")).expanduser()
        det_name = "PP-OCRv5_mobile_det"
        rec_name = f"{RECOGNIZERS[self.locale]}_PP-OCRv5_mobile_rec"
        for name in (det_name, rec_name):
            if any(not (root / name / file).is_file()
                   for file in ("inference.yml", "inference.json", "inference.pdiparams")):
                raise ValueError(f"Missing local OCR files for {name}. Check RYZE_OCR_MODELS.")
        return PaddleOCR(
            text_detection_model_name=det_name, text_detection_model_dir=str(root / det_name),
            text_recognition_model_name=rec_name, text_recognition_model_dir=str(root / rec_name),
            use_doc_orientation_classify=False, use_doc_unwarping=False, use_textline_orientation=False,
            device="cpu", enable_mkldnn=False, cpu_threads=2, text_det_limit_side_len=1600,
            text_det_limit_type="max", text_rec_score_thresh=0,
        )

    def read(self, image, reference):
        self.regions += 1
        if self.regions > MAX_REGIONS:
            raise ValueError("Split the document into sections of at most 100 scanned pages or regions.")
        if self.engine is None:
            self.engine = self._load()
        lines = []
        for result in self.engine.predict(image):
            for index, (text, score) in enumerate(zip(result["rec_texts"], result["rec_scores"]), 1):
                if not text.strip():
                    continue
                warning = f"Low OCR confidence ({float(score):.0%}). Check against the original." if score < .85 else None
                entry = block(f"{reference}, line {index}", text, "ocr", warning)
                entry["confidence"] = float(score)
                lines.append(entry)
        if not lines:
            return [block(reference, "", "ocr", "OCR found no readable text.")]
        return lines


def extract_image(input_file, ocr, reference="Image", expected_format=None):
    import numpy
    from PIL import Image, ImageOps

    with Image.open(input_file, formats=["PNG", "JPEG", "WEBP", "TIFF", "BMP"]) as image:
        if image.width * image.height > MAX_PIXELS or getattr(image, "n_frames", 1) > 1:
            raise ValueError("Choose a single-frame image up to 20 megapixels.")
        if expected_format is not None and image.format != expected_format:
            raise ValueError("The filename extension does not match the image format.")
        rgb = ImageOps.exif_transpose(image).convert("RGB")
        return ocr.read(numpy.asarray(rgb)[:, :, ::-1].copy(), reference)


def extract_pdf(path, ocr):
    import numpy
    import pymupdf

    with path.open("rb") as source:
        if not source.read(5) == b"%PDF-":
            raise ValueError("The uploaded file is not a PDF.")
    blocks = []
    with pymupdf.open(path, filetype="pdf") as pdf:
        if pdf.needs_pass or pdf.is_encrypted:
            raise ValueError("Export an unencrypted copy before importing this PDF.")
        if not 0 < len(pdf) <= 250:
            raise ValueError("Split the PDF into sections of up to 250 pages.")
        for page_number, page in enumerate(pdf, 1):
            ref = f"Page {page_number}"
            native = [entry for entry in page.get_text("blocks", sort=True)
                      if entry[6] == 0 and entry[4].strip()]
            reliable = [entry for entry in native if "\ufffd" not in entry[4]
                        and not any(0xe000 <= ord(char) <= 0xf8ff for char in entry[4])]
            items = []
            for index, entry in enumerate(reliable, 1):
                items.append((entry[1], entry[0], [block(f"{ref}, block {index}", entry[4])]))
            if not reliable or len(reliable) < len(native):
                regions = [(page.rect, ref)]
                items = []
            else:
                regions = []
                images = page.get_image_info()
                if len(images) > 100:
                    raise ValueError("The PDF page has too many embedded images to review safely.")
                for index, info in enumerate(images, 1):
                    rect = pymupdf.Rect(info["bbox"]) & page.rect
                    if rect.is_empty or rect.width < 55 or rect.height < 35:
                        continue
                    # A searchable scan already has native text over its page image.
                    native_lines = sum(bool((rect & pymupdf.Rect(entry[:4])).get_area())
                                       for entry in reliable)
                    if native_lines:
                        continue
                    regions.append((rect, f"{ref}, image {index}"))
            for rect, region_ref in regions:
                if (rect.width <= 0 or rect.height <= 0
                        or rect.width * rect.height * (200 / 72) ** 2 > MAX_PIXELS):
                    raise ValueError("A PDF page or scanned region is too large to render safely.")
                pix = page.get_pixmap(dpi=200, clip=rect, colorspace=pymupdf.csRGB, alpha=False)
                pixels = numpy.frombuffer(pix.samples, numpy.uint8).reshape(pix.height, pix.width, 3)
                read = ocr.read(pixels[:, :, ::-1].copy(), region_ref)
                if len(reliable) < len(native):
                    for line in read:
                        line["warning"] = line["warning"] or "The PDF text layer had unreliable glyphs. Check OCR against the original."
                items.append((rect.y0, rect.x0, read))
            for _, _, extracted in sorted(items, key=lambda item: item[:2]):
                blocks.extend(extracted)
            if sum(len(item["text"]) for item in blocks) > MAX_TEXT:
                raise ValueError("Split the PDF into sections of up to 500,000 extracted characters.")
    return blocks


def extract_docx(path):
    from docx import Document
    from docx.table import Table

    with ZipFile(path) as archive:
        entries = archive.infolist()
        names = {entry.filename for entry in entries}
        expanded_bytes = sum(entry.file_size for entry in entries)
        if ("word/document.xml" not in names or "[Content_Types].xml" not in names
                or len(names) != len(entries) or len(entries) > 2000 or expanded_bytes > 60 * 1024 * 1024
                or any(entry.flag_bits & 1 for entry in entries)):
            raise ValueError("Choose an unencrypted DOCX with at most 60 MB of expanded contents.")
    document = Document(path)
    blocks = []
    for index, item in enumerate(document.iter_inner_content(), 1):
        ref = f"Block {index}"
        if isinstance(item, Table):
            lines = [" | ".join(cell.text for cell in row.cells) for row in item.rows]
            blocks.append(block(f"{ref}, table", "\n".join(lines)))
        else:
            value = item.text
            if item.style and item.style.name.startswith("Heading "):
                level = item.style.name.removeprefix("Heading ")
                if level.isascii() and level.isdigit() and 1 <= int(level) <= 9:
                    value = f"{'#' * int(level)} {value}"
            blocks.append(block(ref, value))
        # Office equations and drawings do not appear in python-docx's plain text.
        root = item._element
        formulae = [" ".join(node.xpath(".//m:t/text()")) for node in root.xpath(".//m:oMath")]
        if formulae:
            blocks.append(block(f"{ref}, equation", "\n".join(formulae), "native",
                                "Word equation structure may be incomplete. Check the notation."))
        if root.xpath(".//w:drawing | .//w:pict"):
            blocks.append(block(f"{ref}, drawing", "", "native",
                                "Embedded drawing or image may contain text. Upload it separately for OCR."))
    return [part for part in blocks if part["text"] or part["warning"]]


def main():
    path, result, locale = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["PADDLE_PDX_CACHE_HOME"] = str(path.parent / "paddlex-cache")
    os.environ["MPLCONFIGDIR"] = str(path.parent / "matplotlib-cache")
    ocr = OCR(locale)
    try:
        if path.suffix == ".docx":
            blocks = extract_docx(path)
        elif path.suffix == ".pdf":
            blocks = extract_pdf(path, ocr)
        else:
            formats = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP",
                       ".tif": "TIFF", ".tiff": "TIFF", ".bmp": "BMP"}
            blocks = extract_image(path, ocr, expected_format=formats[path.suffix])
        data = {"blocks": blocks}
    except ValueError as error:
        data = {"error": str(error)}
    except ImportError:
        data = {"error": "The configured OCR environment is missing an extraction dependency."}
    except Exception as error:
        data = {"error": f"Could not extract this document ({type(error).__name__}). Check the file and local OCR setup."}
        if os.environ.get("RYZE_OCR_DEBUG") == "1":
            raise
    result.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
