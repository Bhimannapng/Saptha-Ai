"""Hybrid MacBook M1 OCR service: Apple Vision (primary on macOS) + Tesseract 5 (secondary/cross-check)."""

from __future__ import annotations

import io
import logging
import platform
import statistics
from dataclasses import dataclass, field

import pytesseract
from PIL import Image, ImageOps

logger = logging.getLogger("saptha.local.ocr")

IS_MACOS = platform.system() == "Darwin"


@dataclass
class OcrPageResult:
    """Structured OCR output with explicit engine metadata, confidence score, and warnings."""

    text: str
    confidence_pct: float
    engine_used: str
    word_count: int
    warnings: list[str] = field(default_factory=list)


def _preprocess_for_tesseract(img: Image.Image) -> Image.Image:
    """Convert to crisp grayscale / upscaled RGB for clean Tesseract reading on small scans."""
    gray = ImageOps.grayscale(img)
    w, h = gray.size
    if w < 1000:
        scale = min(2.0, 1200.0 / max(w, 1))
        gray = gray.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
    return ImageOps.autocontrast(gray)


def _run_apple_vision_ocr(image_bytes: bytes) -> OcrPageResult | None:
    """Execute Apple Neural Engine VNRecognizeTextRequest on macOS."""
    if not IS_MACOS:
        return None
    try:
        import Quartz  # type: ignore
        import Vision  # type: ignore
        from Foundation import NSData  # type: ignore

        ns_data = NSData.dataWithBytes_length_(image_bytes, len(image_bytes))
        ci_image = Quartz.CIImage.imageWithData_(ns_data)
        if ci_image is None:
            return None

        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        request.setUsesLanguageCorrection_(True)

        handler = Vision.VNImageRequestHandler.alloc().initWithCIImage_options_(ci_image, None)
        success, err = handler.performRequests_error_([request], None)
        if not success or err is not None:
            return None

        observations = request.results() or []
        lines: list[tuple[float, float, str, float]] = []
        confs: list[float] = []
        for obs in observations:
            candidates = obs.topCandidates_(1)
            if not candidates:
                continue
            top = candidates[0]
            txt = str(top.string() or "").strip()
            conf = float(top.confidence() or 0.0)
            if txt:
                box = obs.boundingBox()
                # Sort top-to-bottom (y descending in Vision normalized coords), left-to-right (x ascending)
                lines.append((-float(box.origin.y), float(box.origin.x), txt, conf))
                confs.append(conf)

        lines.sort(key=lambda item: (round(item[0], 2), item[1]))
        joined = "\n".join(item[2] for item in lines).strip()
        avg_conf = round((statistics.fmean(confs) * 100.0), 1) if confs else 0.0
        return OcrPageResult(
            text=joined,
            confidence_pct=avg_conf,
            engine_used="apple_vision",
            word_count=len(joined.split()),
        )
    except Exception as exc:
        logger.warning("Apple Vision OCR fallback triggered: %s", type(exc).__name__)
        return None


def _run_tesseract_ocr(image_bytes: bytes) -> OcrPageResult | None:
    """Run Tesseract 5 OCR via pytesseract returning text and mean word confidence."""
    try:
        img = Image.open(io.BytesIO(image_bytes))
        pre = _preprocess_for_tesseract(img)
        data = pytesseract.image_to_data(pre, output_type=pytesseract.Output.DICT)
        words: list[str] = []
        confs: list[float] = []
        last_line_id: tuple[int, int, int] | None = None
        lines: list[str] = []
        cur_line: list[str] = []

        n_boxes = len(data.get("text", []))
        for i in range(n_boxes):
            txt = (data["text"][i] or "").strip()
            conf_raw = float(data["conf"][i])
            key = (int(data["block_num"][i]), int(data["par_num"][i]), int(data["line_num"][i]))
            if key != last_line_id:
                if cur_line:
                    lines.append(" ".join(cur_line))
                    cur_line = []
                last_line_id = key
            if txt:
                cur_line.append(txt)
                words.append(txt)
                if conf_raw >= 0:
                    confs.append(conf_raw)
        if cur_line:
            lines.append(" ".join(cur_line))

        joined = "\n".join(lines).strip()
        avg_conf = round(statistics.fmean(confs), 1) if confs else 0.0
        return OcrPageResult(
            text=joined,
            confidence_pct=avg_conf,
            engine_used="tesseract",
            word_count=len(words),
        )
    except Exception as exc:
        logger.warning("Tesseract OCR failed: %s", type(exc).__name__)
        return None


def run_hybrid_ocr(image_bytes: bytes, prefer_vision: bool = True) -> OcrPageResult:
    """Run Apple Vision first on macOS and verify/fallback with Tesseract 5."""
    warnings: list[str] = []
    vision_res = _run_apple_vision_ocr(image_bytes) if (IS_MACOS and prefer_vision) else None

    # Use Vision alone when clean high-confidence text is returned; cross-check Tesseract when sparse or low-confidence
    if vision_res and vision_res.confidence_pct >= 72.0 and vision_res.word_count >= 8:
        return vision_res

    tess_res = _run_tesseract_ocr(image_bytes)
    if vision_res and tess_res:
        # Pick richer / higher-confidence OCR result and report secondary cross-check
        chosen = vision_res if (vision_res.word_count * (vision_res.confidence_pct + 1)) >= (tess_res.word_count * (tess_res.confidence_pct + 1)) else tess_res
        chosen.engine_used = f"hybrid_vision_tesseract(used={chosen.engine_used})"
        if chosen.confidence_pct < 65.0:
            warnings.append(f"Low OCR confidence ({chosen.confidence_pct}%); manual verification recommended.")
        chosen.warnings.extend(warnings)
        return chosen

    if vision_res:
        if vision_res.confidence_pct < 65.0:
            vision_res.warnings.append(f"Low Apple Vision OCR confidence ({vision_res.confidence_pct}%).")
        return vision_res

    if tess_res:
        if tess_res.confidence_pct < 65.0:
            tess_res.warnings.append(f"Low Tesseract OCR confidence ({tess_res.confidence_pct}%).")
        return tess_res

    return OcrPageResult(
        text="",
        confidence_pct=0.0,
        engine_used="none",
        word_count=0,
        warnings=["Both Apple Vision and Tesseract OCR were unable to read text from this image/page."],
    )
