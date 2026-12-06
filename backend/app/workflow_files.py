import base64
import copy
import hashlib
import io
import json
import re
import zipfile
from pathlib import Path
from fastapi import HTTPException
from .workflow_store import create
from .workflow_core import file_root

MAX_FILE = 8_000_000


def check_docx(content):
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            names = z.namelist()
            if "word/document.xml" not in names:
                raise ValueError()
            if sum(x.file_size for x in z.infolist()) > 40_000_000 or len(names) > 2000:
                raise HTTPException(422, "DOCX 解压后过大。")
            if any("vbaproject" in n.casefold() for n in names):
                raise HTTPException(422, "不支持含宏的文档。")
            for n in names:
                if n.endswith(".rels"):
                    from xml.etree import ElementTree

                    root = ElementTree.fromstring(z.read(n))
                    for rel in root:
                        if rel.attrib.get("TargetMode") == "External" and not rel.attrib.get(
                            "Type", ""
                        ).endswith("/hyperlink"):
                            raise HTTPException(422, "模板包含外部资源，请嵌入图片后重新上传。")
    except (zipfile.BadZipFile, ValueError, KeyError):
        raise HTTPException(422, "文件不是有效的 DOCX。")


def save_upload(session, payload):
    name = Path(payload.filename.replace("\\", "/")).name
    ext = Path(name).suffix.lower()
    if ext not in {".pdf", ".txt", ".docx"} or (payload.purpose == "template" and ext != ".docx"):
        raise HTTPException(422, "请上传 PDF、TXT 或 DOCX；信纸模板只支持 DOCX。")
    try:
        content = base64.b64decode(payload.content_base64, validate=True)
    except Exception:
        raise HTTPException(422, "文件内容无效，请重新选择文件。")
    if not content or len(content) > MAX_FILE:
        raise HTTPException(422, "文件不能为空，且不能超过 8MB。")
    if ext == ".pdf" and not content.startswith(b"%PDF-"):
        raise HTTPException(422, "文件不是有效的 PDF。")
    if ext == ".docx":
        check_docx(content)
    data = {
        "name": name,
        "extension": ext,
        "size": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        "purpose": payload.purpose,
        "status": "stored",
    }
    row = create(session, "template" if payload.purpose == "template" else "file", data)
    path = file_root(session) / (row.id + ext)
    path.write_bytes(content)
    return row


def read_file(session, row):
    path = file_root(session) / (row.id + row.data.get("extension", ".txt"))
    if not path.exists():
        raise ValueError("原始文件缺失，请重新上传；已有核对资料仍保留。")
    return path.read_bytes()


def extract_pages(session, row):
    return extract_content(read_file(session, row), row.data["extension"])


def docx_text(content):
    """Read nested text boxes and cells in document order, without rendering or OCR."""
    from docx import Document
    from xml.etree import ElementTree

    document = Document(io.BytesIO(content))
    word = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    compatibility = '{http://schemas.openxmlformats.org/markup-compatibility/2006}'
    parts = []

    def visit(node):
        if node.tag == compatibility + 'AlternateContent':
            # Modern and legacy drawing representations describe the same content.
            choices = list(node)
            selected = next((n for n in choices if n.tag == compatibility + 'Choice'), None)
            if selected is None:
                selected = next((n for n in choices if n.tag == compatibility + 'Fallback'), None)
            if selected is not None:
                visit(selected)
            return
        if node.tag == word + 'del':
            return
        if node.tag == word + 't':
            parts.append(node.text or '')
        elif node.tag == word + 'tab':
            parts.append('\t')
        elif node.tag in {word + 'br', word + 'cr'}:
            parts.append('\n')
        else:
            for child in node:
                visit(child)
        if node.tag in {word + 'p', word + 'tr'}:
            parts.append('\n')

    visit(document.element.body)
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        for name in sorted(archive.namelist()):
            if re.fullmatch(r'word/(?:header|footer)\d*\.xml', name):
                visit(ElementTree.fromstring(archive.read(name)))
    return '\n'.join(line.rstrip() for line in ''.join(parts).splitlines()).strip()


def extract_content(content, ext):
    if ext == ".txt":
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ValueError("文本不是 UTF-8 编码，请直接粘贴内容。")
        if len(text) > 150000:
            raise ValueError('文本超过处理范围，请拆分上传；没有截断后继续识别。')
        if not text.strip():
            raise ValueError('文件没有可读取文字，请检查文件或粘贴简历文字。')
        return [{"page": 1, "text": text}]
    if ext == ".docx":
        text = docx_text(content)
        if not text.strip():
            raise ValueError(
                'DOCX 没有可读取文字，可能只有图片。请粘贴文字或上传文字版文件；未调用模型。'
            )
        if len(text) > 150000:
            raise ValueError('DOCX 文字超过处理范围，请拆分上传；没有截断后继续识别。')
        return [
            {
                "page": None,
                "text": text,
                "location": "DOCX 正文、文本框、表格与页眉页脚，非渲染页码",
            }
        ]
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            raise ValueError("PDF 已加密，请上传未加密副本或粘贴文本。")
        if len(reader.pages) > 30:
            raise ValueError("资料超过 30 页，请拆分后上传。")
        pages = [
            {"page": i + 1, "text": p.extract_text() or ""} for i, p in enumerate(reader.pages)
        ]
        if sum(len(p["text"].strip()) for p in pages) < 80:
            raise ValueError(
                "PDF 没有足够可提取文字，可能是扫描件。请改用文本 PDF、粘贴文本或人工补录；这不代表你没有经历。"
            )
        if sum(len(p["text"]) for p in pages) > 150000:
            raise ValueError("PDF 文字超过处理范围，请拆分上传。")
        return pages
    except ValueError:
        raise
    except Exception:
        raise ValueError("PDF 无法解析，请重新导出文本 PDF 或粘贴内容。")


def locate(pages, quote):
    if not quote:
        return {"page": None, "quote": "", "verified": False}
    for page in pages:
        start = page["text"].find(quote)
        if start >= 0:
            return {
                "page": page.get("page"),
                "start": start,
                "end": start + len(quote),
                "quote": quote,
                "verified": True,
            }
    return {"page": None, "quote": quote[:1000], "verified": False}


ALLOWED_PATHS = {
    "education.university",
    "education.major",
    "education.gpa.value",
    "education.gpa.scale",
    "education.average_score.value",
    "education.average_score.scale",
    "education.courses",
    "language.IELTS",
    "language.TOEFL",
    "standardized_test.GRE",
    "standardized_test.GMAT",
}


def path_get(data, path):
    for part in path.split("."):
        if not isinstance(data, dict):
            return None
        data = data.get(part)
    return data


def path_set(data, path, value):
    parts = path.split(".")
    target = data
    for part in parts[:-1]:
        if not isinstance(target.get(part), dict):
            target[part] = {}
        target = target[part]
    if path.endswith((".value", ".scale", ".IELTS", ".TOEFL", ".GRE", ".GMAT")):
        value = None if value in (None, "") else float(value)
    if path == "education.courses" and isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (ValueError, TypeError):
            parsed = None
        value = (
            parsed
            if isinstance(parsed, list) and all(isinstance(x, str) for x in parsed)
            else [x.strip() for x in value.split("\n") if x.strip()]
        )
    target[parts[-1]] = value
    if path in {
        "language.IELTS",
        "language.TOEFL",
        "standardized_test.GRE",
        "standardized_test.GMAT",
    }:
        root, name = parts
        data[root][name + "_status"] = "has_value" if value is not None else "unknown"


def count_text(text):
    # CJK characters count individually; Latin words use code-defined word boundaries.
    cjk = len(re.findall(r"[\u3400-\u9fff]", text))
    latin = len(
        re.findall(
            r"[^\W\d_]+(?:['’-][^\W\d_]+)*|\d+(?:[.,]\d+)*",
            re.sub(r"[\u3400-\u9fff]", " ", text),
            re.UNICODE,
        )
    )
    words = cjk + latin
    return {
        "words": words,
        "characters": len(text),
        "characters_no_spaces": sum(not c.isspace() for c in text),
        "reading_seconds": round(words / 2.2),
    }


def build_docx(session, document, template=None, recommender=None):
    from docx import Document
    from docx.shared import Inches, Pt
    from docx.oxml import OxmlElement
    from docx.text.paragraph import Paragraph

    data = document.data
    if template:
        raw = read_file(session, template)
        check_docx(raw)
        doc = Document(io.BytesIO(raw))
    else:
        doc = Document()
        section = doc.sections[0]
        section.page_width = Inches(8.5)
        section.page_height = Inches(11)
        section.top_margin = section.bottom_margin = Inches(0.8)
        section.left_margin = section.right_margin = Inches(0.9)
        style = doc.styles["Normal"]
        style.font.name = "Calibri"
        style.font.size = Pt(11)
        style.paragraph_format.line_spacing = 1.15
        style.paragraph_format.space_after = Pt(8)
    draft = (
        "供推荐人审阅的未认可草稿"
        if data["type"] in {"academic_letter", "professional_letter"}
        else "申请文书草稿"
    )
    mapping = {
        "{{TITLE}}": data["title"],
        "{{RECOMMENDER_NAME}}": (recommender.data["name"] if recommender else "[待提供推荐人姓名]"),
        "{{RECOMMENDER_TITLE}}": (recommender.data.get("title", "") if recommender else ""),
        "{{ORGANIZATION}}": (recommender.data.get("organization", "") if recommender else ""),
        "{{CONTACT_EMAIL}}": (recommender.data.get("email", "") if recommender else ""),
    }
    groups = [doc.paragraphs]
    for sec in doc.sections:
        groups += [sec.header.paragraphs, sec.footer.paragraphs]
        for area in (sec.header, sec.footer):
            for table in area.tables:
                groups += [cell.paragraphs for row in table.rows for cell in row.cells]
    for table in doc.tables:
        groups += [cell.paragraphs for row in table.rows for cell in row.cells]
    inserted = False
    for group in groups:
        for p in list(group):
            if "{{DOCUMENT_BODY}}" in p.text:
                # Keep paragraph properties and all surrounding template structure.
                p.text = p.text.replace("{{DOCUMENT_BODY}}", "")
                anchor = p
                for block in data.get("content", "").split("\n"):
                    el = OxmlElement("w:p")
                    if p._p.pPr is not None:
                        el.append(copy.deepcopy(p._p.pPr))
                    anchor._p.addnext(el)
                    anchor = Paragraph(el, p._parent)
                    anchor.add_run(block)
                inserted = True
            for marker, value in mapping.items():
                if marker in p.text:
                    # Prefer run-level replacement; only rebuild if a marker spans runs.
                    if any(marker in run.text for run in p.runs):
                        for run in p.runs:
                            run.text = run.text.replace(marker, value)
                    else:
                        p.text = p.text.replace(marker, value)
    if not inserted:
        if not template:
            doc.add_heading(data["title"], 0)
        for block in data.get("content", "").split("\n"):
            doc.add_paragraph(block)
    # Draft marking is explicit, and existing header/footer contents remain in place.
    for sec in doc.sections:
        p = sec.footer.add_paragraph(draft)
        p.style = doc.styles["Normal"]
        for run in p.runs:
            run.font.size = Pt(8)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()
