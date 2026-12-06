"""Authorized ICD-10, ICD-9, and Thai Audit Guideline knowledge base indexer and searcher.

Reads ONLY the authorized reference PDFs bundled with the project:
- ICD-10: knowledge/V1.pdf (or knowledge_base/V1.pdf)
- ICD-9:  knowledge/icd-9.pdf (or knowledge_base/icd-9.pdf)
- Thai NHSO Audit Guideline (2562): knowledge_base/คู่มือแนวทางการตรวจสอบ-ปี2562.pdf

Builds and caches structured JSON indexes in ``knowledge_base/`` without
modifying ``.agents/skills/`` or inventing any external codes.
"""

from __future__ import annotations

import json
import pathlib
import re
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional

import pymupdf

pymupdf.TOOLS.mupdf_display_errors(False)

BASE_DIR = pathlib.Path(__file__).resolve().parents[1]
KNOWLEDGE_DIR = BASE_DIR / "knowledge"
KNOWLEDGE_BASE_DIR = BASE_DIR / "knowledge_base"

ICD10_INDEX_PATH = KNOWLEDGE_BASE_DIR / "icd10_index.json"
ICD9_INDEX_PATH = KNOWLEDGE_BASE_DIR / "icd9_index.json"
AUDIT_GUIDELINE_INDEX_PATH = KNOWLEDGE_BASE_DIR / "audit_guidelines_index.json"

AUDIT_GUIDELINE_PDF_CANDIDATES = [
    KNOWLEDGE_BASE_DIR / "คู่มือแนวทางการตรวจสอบ-ปี2562.pdf",
    KNOWLEDGE_DIR / "คู่มือแนวทางการตรวจสอบ-ปี2562.pdf",
]
GUIDELINE_2017_PDF_CANDIDATES = [
    KNOWLEDGE_BASE_DIR / "Guideline 2017.pdf",
    KNOWLEDGE_DIR / "Guideline 2017.pdf",
]

# Minimal search-query synonym expansions (used only to improve recall against
# official PDF wording; returned codes ALWAYS come strictly from the PDF index).
SEARCH_SYNONYMS: Dict[str, List[str]] = {
    "colonic": ["colon"],
    "colon": ["colonic", "large intestine"],
    "polypectomy": ["excision of lesion", "destruction of lesion", "polypectomy"],
    "type 2": ["non-insulin-dependent", "type ii", "type 2"],
    "type 1": ["insulin-dependent", "type i", "type 1"],
    "t2dm": ["type 2 diabetes mellitus", "non-insulin-dependent diabetes mellitus"],
    "no documented complications": ["without complications"],
    "hypertension": ["hypertensive", "essential hypertension"],
    "ht": ["essential hypertension", "hypertension"],
    "ca": ["malignant neoplasm", "carcinoma"],
    "scc": ["squamous cell carcinoma", "malignant neoplasm", "skin"],
    "metastasis": ["secondary malignant neoplasm"],
    "metastases": ["secondary malignant neoplasm"],
    "bph": ["hyperplasia of prostate", "prostate"],
    "copd": ["chronic obstructive pulmonary disease"],
    "gerd": ["gastro-oesophageal reflux disease", "reflux"],
    "ida": ["iron deficiency anaemia", "anaemia"],
    "af": ["atrial fibrillation", "fibrillation"],
    "ar": ["allergic rhinitis", "rhinitis"],
    "allergic rhinitis": ["allergic rhinitis", "unspecified"],
    "allergic conjunctivitis": ["acute atopic conjunctivitis", "conjunctivitis"],
    "oa": ["arthrosis", "gonarthrosis", "osteoarthritis"],
    "primary oa": ["primary gonarthrosis", "gonarthrosis", "arthrosis"],
    "both knees": ["bilateral"],
    "both eyes": ["bilateral"],
    "fb": ["foreign body"],
    "i&d": ["incision with drainage", "incision and drainage", "skin", "subcutaneous"],
    "for rt": ["radiotherapy session", "radiotherapy"],
    "beam rt": ["teleradiotherapy", "radiotherapy", "linear", "accelerator"],
    "linac": ["teleradiotherapy", "linear", "accelerator", "photons", "electrons"],
    "for chemotherapy": ["chemotherapy session", "antineoplastic"],
    "chemotherapy": ["chemotherapeutic", "antineoplastic", "infusion", "injection", "cancer"],
    "iv chemotherapy": ["injection or infusion of cancer chemotherapeutic substance", "chemotherapeutic", "antineoplastic"],
    "ingrown": ["ingrowing nail", "ingrowing"],
    "laceration": ["open wound"],
    "lipoma": ["benign lipomatous neoplasm", "lipomatous"],
    "myoma": ["leiomyoma", "uterus"],
    "keloid": ["hypertrophic scar", "keloid"],
    "callus": ["corns and callosities", "callus", "callosities"],
    "verruca": ["viral warts", "verruca", "warts"],
    "wart": ["viral warts", "destruction", "skin", "lesion"],
    "neck pain": ["cervicalgia"],
    "renal stone": ["calculus of kidney", "calculus"],
    "systolic heart failure": ["congestive heart failure", "heart failure"],
    "heart failure": ["congestive heart failure", "heart failure"],
    "endometrium": ["endometrium", "corpus uteri"],
    "cervix": ["cervix uteri"],
    "superficial burn": ["burn of first degree", "burn"],
    "burn": ["burn of", "first degree"],
    "fatty liver": ["fatty", "liver", "nonalcoholic"],
    "non-alcoholic": ["nonalcoholic", "nafld", "fatty"],
    "primary osteoporosis": ["postmenopausal osteoporosis", "osteoporosis"],
    "acute gout": ["gout", "unspecified"],
    "follow-up": ["follow up", "aftercare", "orthopaedic"],
    "suture": ["sutures", "stitch", "dressing", "attention to surgical dressings"],
    "suturing": ["closure of skin", "subcutaneous tissue", "sutures"],
    "visit for removal": ["attention to surgical dressings and sutures", "removal of sutures"],
    "physiotherapy": ["other physical therapy", "therapeutic", "exercises"],
    "stretching of": ["other physical therapy", "therapeutic", "exercises"],
    "for tetanus": ["need for immunization against tetanus"],
    "for bcg": ["need for immunization against tuberculosis", "bcg"],
    "for typhoid": ["need for immunization against typhoid"],
    "for hepatitis b": ["need for immunization against", "viral hepatitis"],
    "for influenza": ["need for immunization against influenza"],
    "for pre-exposure rabies": ["need for immunization against rabies"],
    "tetanus toxoid vaccination": ["administration of tetanus toxoid"],
    "hepatitis b vaccination": ["prophylactic administration of vaccine against other diseases"],
    "bcg vaccination": ["vaccination against tuberculosis", "bcg"],
    "typhoid vaccination": ["vaccination against typhoid", "tab"],
    "rabies vaccination": ["vaccination against rabies"],
    "influenza vaccination": ["prophylactic vaccination against influenza"],
    "vaccination": ["immunization", "vaccine", "administration"],
    "nail avulsion": ["removal of nail", "nail bed"],
    "paring of callus": ["debridement of nail", "nail bed"],
    "cryotherapy": ["other local excision or destruction of lesion", "cryosurgery", "skin"],
    "excision": ["local excision", "destruction", "lesion", "skin", "subcutaneous"],
    "intra-articular": ["injection of therapeutic substance into joint"],
    "steroid injection": ["injection of therapeutic substance", "tendon", "joint", "bursa"],
    "cerumen": ["irrigation of ear", "cerumen"],
    "knife": ["contact with other sharp objects", "sharp"],
    "slipping": ["fall on same level from slipping"],
    "struck against": ["striking against", "struck"],
    "hot cooking oil": ["contact with hot drinks, food, fats and cooking oils"],
    "plaster": ["cast", "splint"],
    "phimosis": ["phimosis", "prepuce"],
    "circumcision": ["circumcision"],
    "tracheostomy": ["tracheostomy", "tracheotomy"],
    "bartholin": ["bartholin"],
    "gestation": ["pregnancy", "pregnant"],
    "pregnancy": ["pregnant", "maternal", "obstetric"],
    "artificial leg": ["prosthesis", "prosthetic", "fitting", "artificial"],
    "prosthetic": ["artificial", "prosthesis", "fitting"],
}

STOPWORDS = {
    "of", "the", "and", "or", "in", "on", "for", "to", "with", "without",
    "due", "from", "by", "at", "as", "a", "an", "other", "unspecified",
    "nos", "not", "elsewhere", "classified", "care", "post",
    "lt", "rt", "under", "la", "documented", "no", "visit",
}

ICD10_CODE_RE = re.compile(r"^([A-TV-Z]\d{2}(?:\.\d{1,2})?)\s*(.*)$")
ICD9_CODE_RE = re.compile(r"^(\d{2}(?:\.\d{1,2})?)\s+(.+)$")


def _decode_chars_plus29(text: str) -> str:
    ligatures = {
        "\u00bf": "fi",
        "\u00c0": "fl",
        "\u00c1": "ffi",
        "\u00c2": "ffl",
        "\u00be": "ff",
        "\u00b1": "–",
        "\u00b6": "•",
    }
    out_chars: List[str] = []
    for ch in text:
        if ch in ligatures:
            out_chars.append(ligatures[ch])
        else:
            code = ord(ch)
            if code == 32:
                out_chars.append(" ")
            elif 3 <= code <= 95:
                out_chars.append(chr(code + 29))
            else:
                out_chars.append(ch)
    return "".join(out_chars)


def _decode_who_shifted_line(line: str) -> str:
    """Decode WHO ICD-10 PDF lines that use a -29 ASCII font encoding shift."""
    if "\x03" not in line and not re.search(r"[\x00-\x1f]", line):
        return line
    return _decode_chars_plus29(line)


def _looks_who_shifted_span(txt: str, flags: int, font: str) -> bool:
    if "\x03" in txt or re.search(r"[\x00-\x1f]", txt):
        return True
    if flags in (0, 2, 16) and "Arial" in font:
        return True
    s = txt.strip()
    if s == "126":
        return True
    if len(s) >= 4 and not re.search(r"[a-z]", s):
        dec = _decode_chars_plus29(s)
        if re.fullmatch(r"[A-Za-z][a-z\-/()\[\],.'\s]{2,}", dec) and any(v in dec.lower() for v in "aeiou"):
            return True
    return False


def _extract_who_page_lines(page: Any) -> List[str]:
    """Extract WHO V1.pdf lines via raw dict spans, preserving \\x1c ('9') and decoding -29 shifted fonts."""
    rows: List[Tuple[float, List[Tuple[float, str]]]] = []
    for b in page.get_text("dict").get("blocks", []):
        for l in b.get("lines", []):
            y = round(float(l["bbox"][1]), 1)
            parts: List[Tuple[float, str]] = []
            for s in l.get("spans", []):
                txt = s.get("text", "")
                if _looks_who_shifted_span(txt, int(s.get("flags", 0)), str(s.get("font", ""))):
                    txt = _decode_chars_plus29(txt)
                parts.append((round(float(s["bbox"][0]), 1), txt))
            if parts:
                rows.append((y, parts))

    rows.sort(key=lambda r: r[0])
    merged: List[List[Any]] = []
    for y, parts in rows:
        if merged and abs(merged[-1][0] - y) <= 1.5:
            merged[-1][1].extend(parts)
        else:
            merged.append([y, list(parts)])

    out: List[str] = []
    for _, parts in merged:
        parts.sort(key=lambda x: x[0])
        line_str = " ".join(p[1].strip() for p in parts if p[1].strip())
        if line_str:
            out.append(line_str)
    return out


def _resolve_pdf(candidates: List[pathlib.Path]) -> pathlib.Path:
    for path in candidates:
        if path.exists():
            return path
    raise FileNotFoundError(f"None of the reference PDFs exist: {candidates}")


def _clean_text(text: str) -> str:
    text = re.sub(r"[\x00-\x1f]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _tokenize(text: str) -> List[str]:
    norm = re.sub(r"\bnon[-\s]+([a-z]+)", r"non\1", text.lower())
    raw_tokens = re.findall(r"[a-z0-9]+", norm)
    return [t for t in raw_tokens if len(t) > 1 and t not in STOPWORDS]


def _expand_tokens(tokens: List[str], full_query: str) -> List[str]:
    expanded = list(tokens)
    q_low = full_query.lower()
    for key, syns in SEARCH_SYNONYMS.items():
        if " " not in key and len(key) <= 4:
            matched = key in tokens or bool(re.search(rf"(?<![a-z0-9]){re.escape(key)}(?![a-z0-9])", q_low))
        else:
            matched = key in q_low or key in tokens
        if matched:
            for syn in syns:
                for st in _tokenize(syn):
                    if st not in expanded:
                        expanded.append(st)
    return expanded


def parse_icd10_pdf(pdf_path: pathlib.Path) -> List[Dict[str, Any]]:
    """Extract ICD-10 codes, titles, inclusion terms, shared subdivisions, and source pages from V1.pdf."""
    doc = pymupdf.open(pdf_path)
    entries: Dict[str, Dict[str, Any]] = {}
    current_code: Optional[str] = None
    in_exclusion = False
    pending_code_only: Optional[str] = None
    source_rel = str(pdf_path.relative_to(BASE_DIR)).replace("\\", "/")

    # Shared 4th-char subdivision table state (e.g. Diabetes mellitus E10-E14)
    shared_range: Optional[Tuple[str, int, int]] = None  # (letter, start_num, end_num)
    shared_subs: Dict[str, Dict[str, Any]] = {}
    current_shared_sub: Optional[str] = None

    def _add_entry(code: str, title: str, page_num: int, parent_title: str = "") -> None:
        if code in entries:
            return
        clean_title = _clean_text(title)
        if not clean_title or clean_title in {"=", "-", "–", "±"}:
            return
        entries[code] = {
            "code": code,
            "title": clean_title,
            "parent_title": parent_title,
            "inclusions": [],
            "source": source_rel,
            "page": page_num,
            "system": "ICD-10",
        }

    # Tabular list of inclusions and four-character subcategories starts at page ~101 (skip 3-char TOC list)
    for page_idx in range(98, len(doc)):
        page_num = page_idx + 1
        lines = _extract_who_page_lines(doc[page_idx])
        for raw_line in lines:
            decoded = _clean_text(raw_line)
            if not decoded:
                continue
            # Skip running headers and bare page numbers
            if decoded.isdigit() or decoded.startswith("CHAPTER ") or decoded == "INTERNATIONAL CLASSIFICATION OF DISEASES":
                continue

            # Detect start of a shared fourth-character subdivision block: e.g. "categories E10–E14:" or "(E10–E14)"
            m_shared = re.search(
                r"fourth-character\s+subdivisions.*?\b([A-TV-Z])(\d{2})[–\-±—]([A-TV-Z])(\d{2})\b",
                decoded,
                flags=re.IGNORECASE,
            )
            if m_shared and m_shared.group(1) == m_shared.group(3):
                shared_range = (m_shared.group(1), int(m_shared.group(2)), int(m_shared.group(4)))
                shared_subs = {}
                current_shared_sub = None
                current_code = None
                continue

            # Collect .0 .. .9 lines while inside a shared subdivision block
            if shared_range is not None and not ICD10_CODE_RE.match(decoded):
                m_sub = re.match(r"^(\.\d)[†*]?\s+(.+)$", decoded)
                if m_sub:
                    sub_sfx = m_sub.group(1)
                    sub_title = _clean_text(m_sub.group(2))
                    shared_subs[sub_sfx] = {"title": sub_title, "inclusions": [], "page": page_num, "excl": False}
                    current_shared_sub = sub_sfx
                    continue
                if current_shared_sub:
                    if decoded.startswith("Excl.:"):
                        shared_subs[current_shared_sub]["excl"] = True
                    elif decoded.startswith("Incl.:"):
                        shared_subs[current_shared_sub]["excl"] = False
                        inc_s = _clean_text(decoded[6:])
                        if inc_s:
                            shared_subs[current_shared_sub]["inclusions"].append(inc_s)
                    elif not shared_subs[current_shared_sub].get("excl") and not decoded.startswith(("Use ", "[See", "The following")):
                        cleaned_sub = _clean_text(decoded.lstrip("• "))
                        if cleaned_sub and len(shared_subs[current_shared_sub]["inclusions"]) < 12:
                            shared_subs[current_shared_sub]["inclusions"].append(cleaned_sub)
                    continue

            # Handle code alone on one line followed by title on next line
            if pending_code_only:
                code = pending_code_only
                pending_code_only = None
                if not ICD10_CODE_RE.match(decoded):
                    current_code = code
                    in_exclusion = False
                    parent_t = entries.get(code[:3], {}).get("title", "") if "." in code else ""
                    _add_entry(code, decoded, page_num, parent_title=parent_t)
                    continue

            m = ICD10_CODE_RE.match(decoded)
            if m:
                code = m.group(1)
                rest = _clean_text(m.group(2))
                # Ignore cross-references/ranges like "I10–I15", "G20–G25", "K63.5)"
                if not rest and re.match(r"^[A-TV-Z]\d{2}$", code):
                    pending_code_only = code
                    continue
                if rest.startswith((")", "–", "-", "±", ",", "—", "=")):
                    continue
                if not rest:
                    pending_code_only = code
                    continue

                # Strip dagger/asterisk markers at start of rest
                rest = _clean_text(rest.lstrip("†* "))
                if not rest:
                    continue

                # If we exited the shared subdivision header into its matching 3-char categories (e.g. E10..E14),
                # expand the shared .0..9 subdivisions for this category; stop once past range
                if shared_range is not None and len(code) == 3:
                    rng_letter, rng_lo, rng_hi = shared_range
                    if code[0] == rng_letter and rng_lo <= int(code[1:3]) <= rng_hi:
                        _add_entry(code, rest, page_num)
                        for sub_sfx, sub_info in shared_subs.items():
                            full_sub = f"{code}{sub_sfx}"
                            _add_entry(full_sub, f"{rest} — {sub_info['title']}", page_num, parent_title=rest)
                            if full_sub in entries:
                                entries[full_sub]["inclusions"].extend(sub_info["inclusions"])
                        current_code = code
                        in_exclusion = False
                        continue
                    elif shared_subs:
                        shared_range = None
                        shared_subs = {}
                        current_shared_sub = None

                current_code = code
                in_exclusion = False
                parent_t = entries.get(code[:3], {}).get("title", "") if "." in code else ""
                _add_entry(code, rest, page_num, parent_title=parent_t)
                continue

            if current_code and current_code in entries:
                if decoded.startswith("Excl.:"):
                    in_exclusion = True
                    continue
                if decoded.startswith("Incl.:"):
                    in_exclusion = False
                    inc = _clean_text(decoded[6:])
                    if inc:
                        entries[current_code]["inclusions"].append(inc)
                    continue
                if decoded.startswith("Note:") or decoded.startswith("Use additional") or decoded.startswith("[See "):
                    in_exclusion = False
                    continue
                if not in_exclusion and len(entries[current_code]["inclusions"]) < 15:
                    cleaned = _clean_text(decoded.lstrip("• "))
                    if cleaned and not re.search(r"\([A-TV-Z]\d{2}", cleaned):
                        entries[current_code]["inclusions"].append(cleaned)

    result = list(entries.values())
    for item in result:
        parent_t = item.pop("parent_title", "")
        inc_text = "; ".join(item.pop("inclusions", []))
        title_part = f"{item['title']} ({parent_t})" if (parent_t and parent_t.lower() not in item["title"].lower()) else item["title"]
        item["snippet"] = title_part + (f" | {inc_text[:280]}" if inc_text else "")
    return result


def parse_icd9_pdf(pdf_path: pathlib.Path) -> List[Dict[str, Any]]:
    """Extract ICD-9-CM procedure codes, titles, inclusions, and source pages."""
    doc = pymupdf.open(pdf_path)
    entries: Dict[str, Dict[str, Any]] = {}
    current_code: Optional[str] = None
    in_exclusion = False

    for page_idx in range(len(doc)):
        page_num = page_idx + 1
        raw_text = doc[page_idx].get_text("text")
        lines = raw_text.splitlines()
        for raw_line in lines:
            line = _clean_text(raw_line)
            if not line:
                continue
            if line.isdigit() or "New code" in line or "Revised code" in line or "OPERATIONS ON" in line:
                continue
            # Only start after procedure tabular list begins (00.xx / 01.xx around page >= 10)
            if page_num < 10:
                continue

            m = ICD9_CODE_RE.match(line)
            if m:
                code = m.group(1)
                rest = _clean_text(m.group(2).rstrip("®q "))
                # Filter out page footers or year numbers
                if len(code) < 2 or int(code.split(".")[0]) > 99:
                    continue
                if rest.startswith(")") or rest.startswith("-"):
                    continue
                current_code = code
                in_exclusion = False
                if code not in entries:
                    entries[code] = {
                        "code": code,
                        "title": rest,
                        "inclusions": [],
                        "source": str(pdf_path.relative_to(BASE_DIR)).replace("\\", "/"),
                        "page": page_num,
                        "system": "ICD-9",
                    }
                continue

            if current_code and current_code in entries:
                if line.startswith("Excludes:"):
                    in_exclusion = True
                    continue
                if line.startswith("Includes:"):
                    in_exclusion = False
                    inc = _clean_text(line[9:])
                    if inc:
                        entries[current_code]["inclusions"].append(inc)
                    continue
                if line.startswith("Code also"):
                    in_exclusion = False
                    continue
                if not in_exclusion and len(entries[current_code]["inclusions"]) < 15:
                    if not re.search(r"\(\d{2}\.\d{1,2}\)", line):
                        entries[current_code]["inclusions"].append(line)

    result = list(entries.values())
    for item in result:
        inc_text = "; ".join(item.pop("inclusions", []))
        item["snippet"] = f"{item['title']}" + (f" | {inc_text[:280]}" if inc_text else "")
    return result


def _resolve_existing_pdf(candidates: List[pathlib.Path]) -> Optional[pathlib.Path]:
    for path in candidates:
        if path.exists():
            return path
    return None


def _decode_shifted_audit_line(line: str) -> str:
    """Decode +31 ASCII-shifted headings and normalize common Thai legacy font glyphs."""
    if "\u01f0" in line:
        # Decode segments separated by 0x01F0 space marker when ASCII characters are shifted by -31
        parts = line.split("\u01f0")
        decoded_parts: List[str] = []
        for part in parts:
            is_valid_code_or_num = bool(
                re.match(r"^\d+(?:\.\d+)?%?$", part)
                or re.match(r"^[A-TV-Z]\d{2}(?:\.\d{1,2}|-)?$", part, flags=re.IGNORECASE)
                or part in {"ICD-10", "ICD-9", "ICD-10-TM"}
            )
            if (
                part
                and not is_valid_code_or_num
                and all(0x21 <= ord(ch) <= 0x6F for ch in part)
                and any(ch in part for ch in "56789:;<=>?@ABCDEFGHIJKLMNOPQRS/")
                and not re.match(r"^[A-Z][a-z]+$", part)
            ):
                decoded_parts.append("".join(chr(ord(ch) + 31) for ch in part))
            else:
                decoded_parts.append(part)
        line = " ".join(decoded_parts)

    replacements = (
        ("หัตëการ", "หัตถการ"),
        ("ēรÙ", "โรค"),
        ("เกณæ์", "เกณฑ์"),
        ("ผู้ปśวย", "ผู้ป่วย"),
        ("คํา", "คำ"),
        ("นํา", "นำ"),
        ("ตํา", "ตำ"),
        ("จ้ํา", "จ้ำ"),
        ("หลอéเลือééํา", "หลอดเลือดดำ"),
        ("õัณฑ์", "ภัณฑ์"),
        ("ชนิé", "ชนิด"),
        ("č", "ญ"),
        ("Ğ", "ำ"),
    )
    for bad, good in replacements:
        line = line.replace(bad, good)
    return _clean_text(line)


def parse_audit_guideline_pdf(pdf_path: pathlib.Path) -> List[Dict[str, Any]]:
    """Extract clinical audit & coding rules per content page from the 2562 Audit Manual PDF."""
    doc = pymupdf.open(pdf_path)
    entries: List[Dict[str, Any]] = []
    source_rel = str(pdf_path.relative_to(BASE_DIR)).replace("\\", "/")

    # Load known code prefix sets when indexes exist so extracted codes stay valid
    known_10: set[str] = set()
    known_9: set[str] = set()
    if ICD10_INDEX_PATH.exists():
        known_10 = {str(x.get("code", "")).upper() for x in json.loads(ICD10_INDEX_PATH.read_text(encoding="utf-8"))}
    if ICD9_INDEX_PATH.exists():
        known_9 = {str(x.get("code", "")).upper() for x in json.loads(ICD9_INDEX_PATH.read_text(encoding="utf-8"))}

    for page_idx in range(len(doc)):
        page_num = page_idx + 1
        raw_text = doc[page_idx].get_text("text") or ""
        if len(raw_text.strip()) <= 80:
            continue

        raw_lines = [_decode_shifted_audit_line(ln) for ln in raw_text.splitlines()]
        lines = [
            ln
            for ln in raw_lines
            if ln
            and not ln.isdigit()
            and not ln.startswith("Guideline for Medical Document Audit")
        ]
        if not lines:
            continue

        # Skip Table-of-Contents pages dominated by dotted page-number leaders
        dot_leader_lines = sum(1 for ln in lines if "...." in ln)
        if dot_leader_lines >= max(4, int(0.35 * len(lines))):
            continue

        # Detect prominent section/group heading
        title = ""
        for ln in lines[:10]:
            if any(k in ln for k in ("กลุ่มโรค", "กลุ่มอาการ", "กลุ่มหัตถการ", "แนวทาง", "หลักการ", "กรณี")):
                title = ln[:160]
                break
        if not title:
            title = lines[0][:160]

        full_text = "\n".join(lines)
        raw_10 = re.findall(r"\b([A-TV-Z]\d{2}(?:\.\d{1,2})?)\b", full_text)
        raw_9 = re.findall(r"\b(\d{2}\.\d{1,2})\b", full_text)

        icd10_codes: List[str] = []
        for c in raw_10:
            cu = c.upper()
            if (not known_10 or cu in known_10 or cu[:3] in known_10) and cu not in icd10_codes:
                icd10_codes.append(cu)

        icd9_codes: List[str] = []
        for c in raw_9:
            cu = c.upper()
            if (not known_9 or cu in known_9) and cu not in icd9_codes:
                icd9_codes.append(cu)

        # Build concise guideline excerpt focusing on "แนวทางการให้รหัส" / "ข้อควรระวัง"
        excerpt = ""
        for idx_ln, ln in enumerate(lines):
            if any(k in ln for k in ("แนวทางการให้รหัส", "ข้อควรระวัง", "หลักเกณฑ์")):
                excerpt = " ".join(lines[idx_ln : idx_ln + 10])[:650]
                break
        if not excerpt:
            excerpt = " ".join(lines[:10])[:650]

        entries.append({
            "page": page_num,
            "title": title,
            "icd10_codes": icd10_codes[:20],
            "icd9_codes": icd9_codes[:20],
            "excerpt": excerpt,
            "search_text": " ".join(lines)[:2800],
            "source": source_rel,
        })

    return entries


def ensure_indexes(force_rebuild: bool = False) -> Dict[str, int]:
    """Ensure cached JSON indexes exist for ICD-10, ICD-9, and Thai Audit Guidelines PDFs."""
    if force_rebuild:
        _CACHE.clear()
        _TOKEN_INDEX.clear()
        _CODE_MAP.clear()
    audit_pdf = _resolve_existing_pdf(AUDIT_GUIDELINE_PDF_CANDIDATES)
    if (
        not force_rebuild
        and "icd10" in _CACHE
        and "icd9" in _CACHE
        and (audit_pdf is None or "guidelines" in _CACHE or AUDIT_GUIDELINE_INDEX_PATH.exists())
    ):
        counts_cached = {"icd10": len(_CACHE["icd10"]), "icd9": len(_CACHE["icd9"])}
        if "guidelines" in _CACHE:
            counts_cached["guidelines"] = len(_CACHE["guidelines"])
        elif AUDIT_GUIDELINE_INDEX_PATH.exists():
            counts_cached["guidelines"] = len(json.loads(AUDIT_GUIDELINE_INDEX_PATH.read_text(encoding="utf-8")))
        return counts_cached

    KNOWLEDGE_BASE_DIR.mkdir(parents=True, exist_ok=True)
    counts: Dict[str, int] = {}

    if force_rebuild or not ICD10_INDEX_PATH.exists():
        v1_pdf = _resolve_pdf([
            KNOWLEDGE_DIR / "V1.pdf",
            KNOWLEDGE_BASE_DIR / "V1.pdf",
            BASE_DIR / ".agents" / "skills" / "icd-process-and-code" / "resources" / "V1_compressed.pdf",
        ])
        icd10_entries = parse_icd10_pdf(v1_pdf)
        ICD10_INDEX_PATH.write_text(json.dumps(icd10_entries, ensure_ascii=False, indent=2), encoding="utf-8")
        counts["icd10"] = len(icd10_entries)
    else:
        counts["icd10"] = len(json.loads(ICD10_INDEX_PATH.read_text(encoding="utf-8")))

    if force_rebuild or not ICD9_INDEX_PATH.exists():
        icd9_pdf = _resolve_pdf([
            KNOWLEDGE_DIR / "icd-9.pdf",
            KNOWLEDGE_BASE_DIR / "icd-9.pdf",
            BASE_DIR / ".agents" / "skills" / "icd-process-and-code" / "resources" / "icd-9.pdf",
        ])
        icd9_entries = parse_icd9_pdf(icd9_pdf)
        ICD9_INDEX_PATH.write_text(json.dumps(icd9_entries, ensure_ascii=False, indent=2), encoding="utf-8")
        counts["icd9"] = len(icd9_entries)
    else:
        counts["icd9"] = len(json.loads(ICD9_INDEX_PATH.read_text(encoding="utf-8")))

    if audit_pdf is not None and (force_rebuild or not AUDIT_GUIDELINE_INDEX_PATH.exists()):
        g_entries = parse_audit_guideline_pdf(audit_pdf)
        AUDIT_GUIDELINE_INDEX_PATH.write_text(json.dumps(g_entries, ensure_ascii=False, indent=2), encoding="utf-8")
        counts["guidelines"] = len(g_entries)
    elif AUDIT_GUIDELINE_INDEX_PATH.exists():
        counts["guidelines"] = len(json.loads(AUDIT_GUIDELINE_INDEX_PATH.read_text(encoding="utf-8")))

    return counts


_CACHE: Dict[str, List[Dict[str, Any]]] = {}
_TOKEN_INDEX: Dict[str, Dict[str, List[int]]] = {}
_CODE_MAP: Dict[str, Dict[str, int]] = {}


def _load_index(kind: str) -> List[Dict[str, Any]]:
    if kind in _CACHE:
        return _CACHE[kind]
    ensure_indexes(force_rebuild=False)
    path = ICD10_INDEX_PATH if kind == "icd10" else ICD9_INDEX_PATH
    data = json.loads(path.read_text(encoding="utf-8"))
    _CACHE[kind] = data

    tok_map: Dict[str, List[int]] = {}
    code_map: Dict[str, int] = {}
    for idx, entry in enumerate(data):
        code_map[entry.get("code", "").lower()] = idx
        entry_tokens = set(_tokenize(entry.get("snippet", "") or entry.get("title", "")))
        entry["_snip_tokens"] = entry_tokens
        entry["_title_tokens"] = set(_tokenize(entry.get("title", "")))
        for tok in entry_tokens:
            tok_map.setdefault(tok, []).append(idx)
    _TOKEN_INDEX[kind] = tok_map
    _CODE_MAP[kind] = code_map
    return data


def _score_entry(
    query: str,
    q_tokens: List[str],
    exp_tokens: List[str],
    entry: Dict[str, Any],
    context_text: str = "",
) -> float:
    title = entry.get("title", "")
    snippet = entry.get("snippet", "")
    title_low = title.lower()
    snip_low = snippet.lower()
    q_low = query.lower().strip()

    # Exact code lookup support (e.g., user searches "K63.5" or "45.42")
    if entry.get("code", "").lower() == q_low:
        return 1.0

    title_tokens = entry.get("_title_tokens") if "_title_tokens" in entry else set(_tokenize(title))
    snip_tokens = entry.get("_snip_tokens") if "_snip_tokens" in entry else set(_tokenize(snippet))
    if not snip_tokens or not exp_tokens:
        return 0.0

    q_set = set(q_tokens)
    exp_set = set(exp_tokens)

    core_title_hits = len(q_set & title_tokens)
    core_snip_hits = len(q_set & snip_tokens)
    exp_title_hits = len(exp_set & title_tokens)
    exp_snip_hits = len(exp_set & snip_tokens)

    if core_snip_hits == 0 and exp_snip_hits == 0:
        return 0.0

    core_ratio = core_snip_hits / max(len(q_set), 1)
    title_ratio = max(core_title_hits / max(len(q_set), 1), 0.9 * (exp_title_hits / max(len(q_set) + 1, 1)))
    exp_ratio = exp_snip_hits / max(len(exp_set), 1)
    fuzzy = SequenceMatcher(None, q_low, title_low).ratio()

    score = 0.40 * core_ratio + 0.34 * min(title_ratio, 1.0) + 0.16 * min(exp_ratio, 1.0) + 0.10 * fuzzy

    code = entry.get("code", "")
    system = entry.get("system", "")

    # Exact substring boost (higher for title match than snippet-only inclusion match)
    has_neoplasm_ctx = any(w in q_low for w in ("ca", "carcinoma", "cancer", "neoplasm", "tumour", "tumor", "lipoma", "myoma", "metastas"))
    is_neoplasm_subsite = system == "ICD-10" and bool(re.match(r"^(?:C\d|D[0-4])", code)) and not has_neoplasm_ctx
    if q_low in title_low:
        score += 0.25
    elif q_low in snip_low:
        score += 0.08
    elif (
        not is_neoplasm_subsite
        and len(title_low) >= 6
        and title_tokens
        and title_tokens <= exp_set
        and re.search(rf"\b{re.escape(title_low)}\b", q_low)
    ):
        score += 0.22

    # Matched synonym phrase literally present in official title (resolves abbreviations like HT, AR, T2DM vs T1DM)
    for syn_key, syn_list in SEARCH_SYNONYMS.items():
        if (" " not in syn_key and len(syn_key) <= 4 and (syn_key in q_set or bool(re.search(rf"(?<![a-z0-9]){re.escape(syn_key)}(?![a-z0-9])", q_low)))) or (
            (" " in syn_key or len(syn_key) > 4) and syn_key in q_low
        ):
            if any(syn in title_low for syn in syn_list):
                score += 0.22
                break

    # Contextual match bonus using clinical context (e.g. "Colonic polyp" + "Colonoscopy" -> large intestine)
    if context_text:
        ctx_tokens = set(_expand_tokens(_tokenize(context_text), context_text))
        ctx_overlap = len((ctx_tokens - q_set) & title_tokens)
        if ctx_overlap > 0:
            score += min(0.18, 0.06 * ctx_overlap)

    # Contextual demotion for obstetric (O-chapter) codes when context has no pregnancy indicators
    ctx_low = (context_text + " " + q_low).lower()
    has_pregnancy_ctx = any(w in ctx_low for w in ("pregnan", "gestation", "obstetric", "postpartum", "puerper"))
    if system == "ICD-10" and code.startswith("O") and not has_pregnancy_ctx:
        score -= 0.28

    # Contextual demotion for congenital (Q-chapter) codes unless congenital/birth context exists
    has_congenital_ctx = any(w in ctx_low for w in ("congenital", "birth", "newborn", "neonat"))
    if system == "ICD-10" and code.startswith("Q") and not has_congenital_ctx:
        score -= 0.25

    # Demote vaccine/drug adverse effect codes (Y40-Y59) for routine immunization requests (Z23-Z27)
    is_immunization_req = any(w in q_low for w in ("vaccination", "immunization", "booster")) or q_low.startswith("for ")
    has_adverse_ctx = any(w in ctx_low for w in ("adverse", "reaction", "poison", "overdose", "allergy to vaccine"))
    if system == "ICD-10" and re.match(r"^Y[45]\d", code) and is_immunization_req and not has_adverse_ctx:
        score -= 0.35

    # Boost Z-chapter encounter codes when query explicitly describes encounter/service ("for ...", "visit for ...", physiotherapy)
    if system == "ICD-10" and code.startswith("Z") and (
        q_low.startswith(("for ", "visit for "))
        or any(w in q_low for w in ("vaccination", "physiotherapy", "stretching", "removal of", "screening"))
    ):
        score += 0.16

    # Negation guards: e.g. "without pathological fracture", "no documented complications"
    if "without pathological fracture" in q_low and "with pathological fracture" in title_low:
        score -= 0.28
    if ("without complication" in q_low or "no documented complication" in q_low) and "without complication" in title_low:
        score += 0.22

    # Roman-numeral "IV" vs "intravenous" guard (e.g. "IV chemotherapy" vs "19.54 Type IV tympanoplasty")
    if system == "ICD-9" and ("chemotherapy" in q_low or "intravenous" in q_low) and "type iv" in title_low:
        score -= 0.35

    # Primary vs Secondary neoplasm guard (C77-C79 should only win when metastasis/secondary is documented)
    if system == "ICD-10" and re.match(r"^C7[789]", code):
        if any(w in q_low for w in ("metastas", "secondary")):
            score += 0.18
        else:
            score -= 0.24

    # Type 1 vs Type 2 diabetes exclusivity guard
    if system == "ICD-10" and re.match(r"^E1[0-4]", code):
        if ("t2dm" in q_set or "type 2" in q_low or "non-insulin" in q_low) and code.startswith("E10"):
            score -= 0.30
        elif ("t1dm" in q_set or "type 1" in q_low or "insulin-dependent" in q_low) and code.startswith("E11") and "non-insulin" not in q_low:
            score -= 0.30

    # Burn injuries belong in T20-T32, not S-chapter wounds
    if system == "ICD-10" and "burn" in q_low and code.startswith("S"):
        score -= 0.20

    # Non-neoplasm queries shouldn't pick C/D0-D4 anatomic subsite headings over actual pathology
    if is_neoplasm_subsite and len(title_tokens) <= 2:
        score -= 0.22

    # Prefer specific 4-char/decimal codes over broad 3-char category headers when matched
    if "." in code:
        score += 0.04

    return max(0.0, round(score, 4))


def search_reference(
    kind: str,
    query: str,
    top_k: int = 5,
    min_score: float = 0.28,
    context_text: str = "",
) -> List[Dict[str, Any]]:
    """Search authorized ICD-10 or ICD-9 index and return ranked candidates with evidence."""
    if not query or not query.strip():
        return []
    entries = _load_index(kind)
    q_tokens = _tokenize(query)
    exp_tokens = _expand_tokens(q_tokens, query)

    # Candidate filtering via inverted token index + exact code lookup
    tok_map = _TOKEN_INDEX.get(kind, {})
    code_map = _CODE_MAP.get(kind, {})
    candidate_indices = set()
    q_low = query.lower().strip()
    if q_low in code_map:
        candidate_indices.add(code_map[q_low])
    for tok in exp_tokens:
        for idx in tok_map.get(tok, ()):
            candidate_indices.add(idx)

    scored: List[Dict[str, Any]] = []
    for idx in candidate_indices:
        entry = entries[idx]
        raw_score = _score_entry(query, q_tokens, exp_tokens, entry, context_text=context_text)
        if raw_score >= min_score:
            scored.append({
                "code": entry["code"],
                "description": entry["title"],
                "evidence_snippet": entry["snippet"],
                "reference_source": entry["source"],
                "reference_page": entry["page"],
                "system": entry["system"],
                "confidence": min(raw_score, 1.0),
                "_raw_score": raw_score,
                "matched_term": query.strip(),
            })

    scored.sort(key=lambda x: (-x["_raw_score"], len(x["code"])))
    for item in scored[:top_k]:
        item.pop("_raw_score", None)
    return scored[:top_k]


def search_icd10(query: str, top_k: int = 5, min_score: float = 0.28, context_text: str = "") -> List[Dict[str, Any]]:
    return search_reference("icd10", query, top_k=top_k, min_score=min_score, context_text=context_text)


def search_icd9(query: str, top_k: int = 5, min_score: float = 0.28, context_text: str = "") -> List[Dict[str, Any]]:
    return search_reference("icd9", query, top_k=top_k, min_score=min_score, context_text=context_text)


def lookup_code_entry(kind: str, code: str) -> Optional[Dict[str, Any]]:
    """Look up an exact ICD-10 or ICD-9 code from the authorized PDF index."""
    if not code or not code.strip():
        return None
    entries = _load_index(kind)
    idx = _CODE_MAP.get(kind, {}).get(code.strip().lower())
    if idx is None:
        return None
    entry = entries[idx]
    return {
        "code": entry["code"],
        "description": entry["title"],
        "reference": f"{entry['source']} (หน้า {entry['page']})",
        "system": entry["system"],
    }


def _load_guidelines() -> List[Dict[str, Any]]:
    if "guidelines" in _CACHE:
        return _CACHE["guidelines"]
    ensure_indexes(force_rebuild=False)
    if not AUDIT_GUIDELINE_INDEX_PATH.exists():
        _CACHE["guidelines"] = []
        return []
    data = json.loads(AUDIT_GUIDELINE_INDEX_PATH.read_text(encoding="utf-8"))
    _CACHE["guidelines"] = data
    return data


def search_guidelines(
    query: str,
    codes: Optional[List[str]] = None,
    top_k: int = 3,
) -> List[Dict[str, Any]]:
    """Search indexed Thai Audit Guidelines (2562) by clinical terms and/or ICD codes."""
    entries = _load_guidelines()
    if not entries:
        return []

    q_clean = _clean_text(query or "").lower()
    en_tokens = _expand_tokens(_tokenize(q_clean), q_clean)
    thai_phrases = [p for p in re.findall(r"[\u0E00-\u0E7F]{3,}", q_clean) if len(p) >= 3]
    code_targets = {str(c).strip().upper() for c in (codes or []) if str(c).strip()}
    code_targets.update(m.upper() for m in re.findall(r"\b(?:[A-TV-Z]\d{2}(?:\.\d{1,2})?|\d{2}\.\d{1,2})\b", q_clean))

    scored: List[Dict[str, Any]] = []
    for entry in entries:
        text_low = (entry.get("search_text") or "").lower()
        title_low = (entry.get("title") or "").lower()
        entry_codes = {c.upper() for c in (entry.get("icd10_codes") or []) + (entry.get("icd9_codes") or [])}

        code_hits = len(code_targets & entry_codes)
        prefix_hits = sum(1 for c in code_targets if len(c) >= 3 and any(ec.startswith(c[:3]) for ec in entry_codes))
        en_hits = sum(1 for tok in en_tokens if tok in text_low)
        title_en_hits = sum(1 for tok in en_tokens if tok in title_low)
        th_hits = sum(1 for ph in thai_phrases if ph in text_low)

        score = 0.0
        if code_hits > 0:
            score += 0.55 + 0.15 * min(code_hits, 3)
        elif prefix_hits > 0:
            score += 0.25
        if en_tokens:
            score += 0.35 * (en_hits / max(len(en_tokens), 1)) + 0.25 * (title_en_hits / max(len(en_tokens), 1))
        if thai_phrases:
            score += 0.45 * (th_hits / max(len(thai_phrases), 1))

        if score >= 0.30:
            scored.append({
                "title": entry["title"],
                "page": entry["page"],
                "source": entry["source"],
                "icd10_codes": entry.get("icd10_codes") or [],
                "icd9_codes": entry.get("icd9_codes") or [],
                "excerpt": entry.get("excerpt") or "",
                "score": round(min(score, 1.0), 4),
            })

    scored.sort(key=lambda x: (-x["score"], x["page"]))
    return scored[:top_k]


def get_knowledge_inventory() -> Dict[str, Any]:
    """Return actual indexing & readability status of all knowledge PDFs."""
    counts = ensure_indexes(force_rebuild=False)
    g2017 = _resolve_existing_pdf(GUIDELINE_2017_PDF_CANDIDATES)
    audit_pdf = _resolve_existing_pdf(AUDIT_GUIDELINE_PDF_CANDIDATES)
    return {
        "icd10_codes": counts.get("icd10", 0),
        "icd9_codes": counts.get("icd9", 0),
        "audit_2562_pages_indexed": counts.get("guidelines", 0),
        "audit_2562_present": audit_pdf is not None,
        "guideline_2017_present": g2017 is not None,
        "guideline_2017_status": "image_only_scan_requires_thai_ocr" if g2017 is not None else "missing",
    }
