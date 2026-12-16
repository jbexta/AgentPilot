from collections.abc import AsyncIterable

import fitz  # PyMuPDF
import qasync
from PySide6.QtWidgets import QMessageBox

from gui import system
from gui.widgets.config_fields import ConfigFields
from utils.helpers import display_message, set_module_type


@set_module_type('Pages')
class Page_Translate_PDF(ConfigFields):
    display_name = 'Translate PDF'
    icon_path = ':/resources/icon-file.png'
    page_type = 'any'

    def __init__(self, parent):
        super().__init__(parent=parent)
        self.schema = [
            {'text': 'Model', 'key': 'model', 'type': 'model',
             'model_kind': 'CHAT', 'popup_params': True,
             'default': 'default'},
            {'text': 'Target language', 'key': 'target_language',
             'type': str, 'default': 'English', 'width': 200},
            {'text': 'Enable OCR', 'key': 'use_ocr', 'type': bool,
             'default': False},
            {'text': 'OCR language', 'key': 'ocr_language', 'type': str,
             'default': 'en', 'width': 120,
             'tooltip': 'EasyOCR language code(s), comma-separated '
                        '(e.g. en; en,fr; ch_sim,en).',
             'visibility_predicate':
                 lambda fields: fields.config.get('use_ocr', False)},
            {'text': 'Source PDF', 'key': 'source_path',
             'type': 'file_picker', 'file_filter': 'PDF Files (*.pdf)',
             'mode': 'open', 'default': '', 'stretch_x': True},
            {'text': 'Output PDF', 'key': 'output_path',
             'type': 'file_picker', 'file_filter': 'PDF Files (*.pdf)',
             'mode': 'save', 'default': '', 'stretch_x': True},
            {'text': 'Translate', 'key': 'translate_button',
             'type': 'button', 'target': self.on_translate,
             'label_position': None},
        ]

    @qasync.asyncSlot()
    async def on_translate(self):
        cfg = self.config
        src = cfg.get('source_path', '').strip()
        dst = cfg.get('output_path', '').strip()
        lang = cfg.get('target_language', '').strip() or 'English'
        model_obj = cfg.get('model')
        use_ocr = bool(cfg.get('use_ocr', False))
        ocr_lang = (cfg.get('ocr_language') or 'en').strip() or 'en'

        if not src or not dst or not model_obj:
            display_message('Source, output, and model are required.',
                            icon=QMessageBox.Warning)
            return

        try:
            warnings = await self._translate_pdf(
                src, dst, lang, model_obj, use_ocr, ocr_lang)
            msg = f'Wrote {dst}'
            if warnings:
                msg += f' ({warnings} span(s) may have been truncated)'
            display_message(msg, icon=QMessageBox.Information)
        except Exception as e:
            display_message(f'Translation failed: {e}',
                            icon=QMessageBox.Critical)

    async def _translate_pdf(self, src, dst, lang, model_obj,
                             use_ocr, ocr_lang):
        doc = fitz.open(src)
        truncated = 0
        total_spans = 0
        try:
            for page in doc:
                spans = self._collect_spans(page)
                if not spans and use_ocr:
                    spans = self._ocr_spans(page, ocr_lang)
                if not spans:
                    continue
                total_spans += len(spans)
                originals = [s['text'] for s in spans]
                translations = await self._translate_batch(
                    originals, lang, model_obj)
                truncated += self._rewrite_page(page, spans, translations)
            doc.save(dst, garbage=4, deflate=True)
        finally:
            doc.close()
        if total_spans == 0:
            if use_ocr:
                raise RuntimeError(
                    'OCR returned no text. Verify the tesseract binary '
                    'and the language pack are installed.')
            raise RuntimeError(
                'PDF has no extractable text. Enable OCR if it is a '
                'scanned document.')
        return truncated

    def _collect_spans(self, page):
        spans = []
        for block in page.get_text('dict')['blocks']:
            for line in block.get('lines', []):
                for span in line.get('spans', []):
                    txt = span.get('text', '').strip()
                    if not txt:
                        continue
                    spans.append({
                        'text': txt,
                        'bbox': fitz.Rect(span['bbox']),
                        'size': span.get('size', 11),
                    })
        return spans

    def _get_easyocr_reader(self, ocr_lang):
        import easyocr

        langs = tuple(s.strip() for s in ocr_lang.split(',') if s.strip())
        cache = getattr(self, '_easyocr_readers', None)
        if cache is None:
            cache = {}
            self._easyocr_readers = cache
        if langs not in cache:
            cache[langs] = easyocr.Reader(list(langs), gpu=False)
        return cache[langs]

    def _ocr_spans(self, page, ocr_lang):
        import numpy as np
        from PIL import Image, ImageOps, ImageEnhance

        reader = self._get_easyocr_reader(ocr_lang)
        zoom = 2.0
        matrix = fitz.Matrix(zoom, zoom)
        pix = page.get_pixmap(matrix=matrix, alpha=False)
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
            pix.height, pix.width, pix.n)

        img = Image.fromarray(arr).convert('L')
        img = ImageOps.autocontrast(img, cutoff=2)
        img = ImageEnhance.Contrast(img).enhance(1.8)
        arr = np.array(img.convert('RGB'))

        results = reader.readtext(arr, detail=1, paragraph=False)

        spans = []
        for bbox_pts, txt, conf in results:
            txt = (txt or '').strip()
            if not txt or conf < 0.3:
                continue
            xs = [p[0] for p in bbox_pts]
            ys = [p[1] for p in bbox_pts]
            x0, x1 = min(xs) / zoom, max(xs) / zoom
            y0, y1 = min(ys) / zoom, max(ys) / zoom
            spans.append({
                'text': txt,
                'bbox': fitz.Rect(x0, y0, x1, y1),
                'size': max(8.0, (y1 - y0) * 0.85),
            })
        return spans

    async def _translate_batch(self, texts, lang, model_obj):
        joined = '\n'.join(texts)
        prompt = (
            f'Translate each line below to {lang}. Output exactly '
            f'{len(texts)} line(s), one translation per input line, '
            f'preserving order. Do not add commentary.\n\n{joined}'
        )
        stream = await system.manager.models.run_model(
            model_obj=model_obj,
            messages=[{'role': 'user', 'content': prompt}],
        )
        out = ''
        if isinstance(stream, AsyncIterable):
            async for resp in stream:
                delta = resp.choices[0].get('delta', {}) or {}
                out += delta.get('content', '') or ''
        else:
            out = stream.choices[0].message.content or ''
        lines = out.strip().split('\n')
        if len(lines) < len(texts):
            lines += [''] * (len(texts) - len(lines))
        return lines[:len(texts)]

    def _rewrite_page(self, page, spans, translations):
        truncated = 0
        for span in spans:
            page.add_redact_annot(span['bbox'], fill=(1, 1, 1))
        page.apply_redactions()
        for span, new_text in zip(spans, translations):
            if not new_text:
                continue
            if not self._fit_text(page, span['bbox'], new_text,
                                  span['size']):
                truncated += 1
        return truncated

    def _fit_text(self, page, bbox, text, base_size):
        size = base_size
        while size >= 4.0:
            rc = page.insert_textbox(
                bbox, text,
                fontsize=size, fontname='helv',
                align=fitz.TEXT_ALIGN_LEFT,
            )
            if rc >= 0:
                return True
            size *= 0.85
        # Last resort: write from baseline, allowing overflow.
        try:
            page.insert_text(
                (bbox.x0, bbox.y1 - 1),
                text, fontsize=max(4.0, base_size * 0.6),
                fontname='helv',
            )
        except Exception:
            return False
        return False
