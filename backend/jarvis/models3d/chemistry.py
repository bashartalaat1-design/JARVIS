"""Chemistry for the molecule mode: formulas, masses and a small molecule library.

Nothing here draws: the frontend gets a SMILES string, parses it with RDKit in the
browser and renders the atoms. This module owns the numbers the panel shows and
the catalogue he can ask for by name, so the answer does not depend on the model
being awake.
"""

from __future__ import annotations

import re
from typing import Any

# Standard atomic weights (g/mol), enough for school chemistry.
ATOMIC_MASS: dict[str, float] = {
    "H": 1.008, "He": 4.003, "Li": 6.94, "Be": 9.012, "B": 10.81, "C": 12.011, "N": 14.007,
    "O": 15.999, "F": 18.998, "Ne": 20.180, "Na": 22.990, "Mg": 24.305, "Al": 26.982,
    "Si": 28.085, "P": 30.974, "S": 32.06, "Cl": 35.45, "Ar": 39.948, "K": 39.098,
    "Ca": 40.078, "Ti": 47.867, "Cr": 51.996, "Mn": 54.938, "Fe": 55.845, "Co": 58.933,
    "Ni": 58.693, "Cu": 63.546, "Zn": 65.38, "Br": 79.904, "Ag": 107.868, "I": 126.904,
    "Ba": 137.327, "Pb": 207.2, "Hg": 200.592, "Sn": 118.710,
}

ATOM_COLOR: dict[str, str] = {
    "H": "#f4f4f4", "C": "#3f4652", "N": "#4f6bff", "O": "#ff5c5c", "F": "#8ef0a8",
    "Cl": "#5ce1e6", "Br": "#a0522d", "I": "#8b5cf6", "S": "#ffd166", "P": "#ff8a3d",
    "Na": "#c792ff", "K": "#b07cff", "Ca": "#9aa4b2", "Mg": "#8ef0a8", "Fe": "#c07a3a",
    "Cu": "#d98b4a", "Zn": "#9aa4b2", "Ag": "#d7d7d7", "Ba": "#8ef0a8", "Pb": "#7a7a8a",
}

ATOM_RADIUS: dict[str, float] = {
    "H": 0.31, "C": 0.72, "N": 0.68, "O": 0.66, "F": 0.57, "Cl": 0.99, "Br": 1.14,
    "I": 1.33, "S": 1.02, "P": 1.07, "Na": 1.66, "K": 2.03, "Ca": 1.76, "Mg": 1.41,
    "Fe": 1.32, "Cu": 1.32, "Zn": 1.22, "Ag": 1.45, "Ba": 2.15, "Pb": 1.46,
}

_TOKEN = re.compile(r"([A-Z][a-z]?)(\d*)|(\()|(\))(\d*)")


def parse_formula(formula: str) -> dict[str, int]:
    """Element counts for a formula, including parentheses like Ca(OH)2.

    Raises ValueError on anything it cannot read, so a typo is reported instead of
    silently producing a wrong molar mass.
    """
    text = str(formula or "").strip()
    if not text:
        raise ValueError("empty formula")
    stack: list[dict[str, int]] = [{}]
    index = 0
    while index < len(text):
        char = text[index]
        if char == "(":
            stack.append({})
            index += 1
            continue
        if char == ")":
            index += 1
            match = re.match(r"\d+", text[index:])
            multiplier = int(match.group(0)) if match else 1
            if match:
                index += len(match.group(0))
            if len(stack) < 2:
                raise ValueError(f"unbalanced parenthesis in {text}")
            group = stack.pop()
            for element, count in group.items():
                stack[-1][element] = stack[-1].get(element, 0) + count * multiplier
            continue
        if char.isupper():
            match = re.match(r"[A-Z][a-z]?", text[index:])
            assert match is not None
            element = match.group(0)
            index += len(element)
            digits = re.match(r"\d+", text[index:])
            count = int(digits.group(0)) if digits else 1
            if digits:
                index += len(digits.group(0))
            if element not in ATOMIC_MASS:
                raise ValueError(f"unknown element {element}")
            stack[-1][element] = stack[-1].get(element, 0) + count
            continue
        raise ValueError(f"unexpected character {char!r} in {text}")
    if len(stack) != 1:
        raise ValueError(f"unbalanced parenthesis in {text}")
    counts = stack[0]
    if not counts:
        raise ValueError(f"no elements in {text}")
    return counts


def molar_mass(formula: str) -> float:
    counts = parse_formula(formula)
    return round(sum(ATOMIC_MASS[element] * count for element, count in counts.items()), 3)


def formula_text(counts: dict[str, int]) -> str:
    """Counts back to a formula string, with the usual CH-first order."""
    order = ["C", "H"] + sorted(element for element in counts if element not in {"C", "H"})
    parts = []
    for element in order:
        count = counts.get(element, 0)
        if not count:
            continue
        parts.append(element if count == 1 else f"{element}{count}")
    return "".join(parts)


# name -> (Arabic name, English name, SMILES, formula)
MOLECULES: dict[str, dict[str, str]] = {
    "water": {"name_ar": "الماء", "name_en": "Water", "smiles": "O", "formula": "H2O", "note": "منحني، زاوية 104.5°"},
    "methane": {"name_ar": "الميثان", "name_en": "Methane", "smiles": "C", "formula": "CH4", "note": "رباعي السطوح"},
    "ammonia": {"name_ar": "الأمونيا", "name_en": "Ammonia", "smiles": "N", "formula": "NH3", "note": "هرمي ثلاثي"},
    "co2": {"name_ar": "ثاني أكسيد الكربون", "name_en": "Carbon dioxide", "smiles": "O=C=O", "formula": "CO2", "note": "خطي"},
    "oxygen": {"name_ar": "الأكسجين", "name_en": "Oxygen", "smiles": "O=O", "formula": "O2", "note": "رابطة مزدوجة"},
    "hydrogen": {"name_ar": "الهيدروجين", "name_en": "Hydrogen", "smiles": "[H][H]", "formula": "H2", "note": "أبسط جزيء"},
    "ethanol": {"name_ar": "الإيثانول", "name_en": "Ethanol", "smiles": "CCO", "formula": "C2H6O", "note": "كحول"},
    "benzene": {"name_ar": "البنزين", "name_en": "Benzene", "smiles": "c1ccccc1", "formula": "C6H6", "note": "حلقة عطرية"},
    "glucose": {"name_ar": "الجلوكوز", "name_en": "Glucose", "smiles": "OC[C@H]1OC(O)[C@H](O)[C@@H](O)[C@@H]1O", "formula": "C6H12O6", "note": "سكر سداسي"},
    "hcl": {"name_ar": "حمض الهيدروكلوريك", "name_en": "Hydrochloric acid", "smiles": "Cl", "formula": "HCl", "note": "حمض قوي"},
    "sulfuric": {"name_ar": "حمض الكبريتيك", "name_en": "Sulfuric acid", "smiles": "OS(=O)(=O)O", "formula": "H2SO4", "note": "حمض قوي"},
    "naoh": {"name_ar": "هيدروكسيد الصوديوم", "name_en": "Sodium hydroxide", "smiles": "[Na+].[OH-]", "formula": "NaOH", "note": "قاعدة قوية"},
    "nacl": {"name_ar": "كلوريد الصوديوم", "name_en": "Sodium chloride", "smiles": "[Na+].[Cl-]", "formula": "NaCl", "note": "ملح الطعام"},
    "caffeine": {"name_ar": "الكافيين", "name_en": "Caffeine", "smiles": "Cn1cnc2c1c(=O)n(C)c(=O)n2C", "formula": "C8H10N4O2", "note": "منبه"},
    "aspirin": {"name_ar": "الأسبرين", "name_en": "Aspirin", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "formula": "C9H8O4", "note": "مسكن"},
    "acetone": {"name_ar": "الأسيتون", "name_en": "Acetone", "smiles": "CC(C)=O", "formula": "C3H6O", "note": "مذيب"},
    "acetic": {"name_ar": "حمض الأسيتيك", "name_en": "Acetic acid", "smiles": "CC(=O)O", "formula": "C2H4O2", "note": "حمض ضعيف (الخل)"},
    "propane": {"name_ar": "البروبان", "name_en": "Propane", "smiles": "CCC", "formula": "C3H8", "note": "غاز البوتاجاز"},
    "butane": {"name_ar": "البيوتان", "name_en": "Butane", "smiles": "CCCC", "formula": "C4H10", "note": "وقود"},
    "ethylene": {"name_ar": "الإيثيلين", "name_en": "Ethene", "smiles": "C=C", "formula": "C2H4", "note": "رابطة مزدوجة"},
    "nitrogen": {"name_ar": "النيتروجين", "name_en": "Nitrogen", "smiles": "N#N", "formula": "N2", "note": "رابطة ثلاثية"},
    "ozone": {"name_ar": "الأوزون", "name_en": "Ozone", "smiles": "[O-][O+]=O", "formula": "O3", "note": "منحني"},
    "h2o2": {"name_ar": "فوق أكسيد الهيدروجين", "name_en": "Hydrogen peroxide", "smiles": "OO", "formula": "H2O2", "note": "مطهر"},
    "glycine": {"name_ar": "الجليسين", "name_en": "Glycine", "smiles": "NCC(=O)O", "formula": "C2H5NO2", "note": "أبسط حمض أميني"},
    "urea": {"name_ar": "اليوريا", "name_en": "Urea", "smiles": "NC(=O)N", "formula": "CH4N2O", "note": "سماد"},
    "vitaminc": {"name_ar": "فيتامين C", "name_en": "Vitamin C", "smiles": "OC[C@H](O)[C@H]1OC(=O)C(O)=C1O", "formula": "C6H8O6", "note": "مضاد أكسدة"},
    "so2": {"name_ar": "ثاني أكسيد الكبريت", "name_en": "Sulfur dioxide", "smiles": "O=S=O", "formula": "SO2", "note": "منحني"},
    "hcn": {"name_ar": "سيانيد الهيدروجين", "name_en": "Hydrogen cyanide", "smiles": "C#N", "formula": "HCN", "note": "خطي"},
    "formaldehyde": {"name_ar": "الفورمالدهيد", "name_en": "Formaldehyde", "smiles": "C=O", "formula": "CH2O", "note": "مستوي"},
    "methanol": {"name_ar": "الميثانول", "name_en": "Methanol", "smiles": "CO", "formula": "CH4O", "note": "كحول"},
}

# Spelling he is likely to type, Arabic and English, mapped to the library key.
ALIASES: dict[str, str] = {
    "ماء": "water", "الماء": "water", "water": "water", "h2o": "water",
    "ميثان": "methane", "الميثان": "methane", "methane": "methane", "ch4": "methane",
    "امونيا": "ammonia", "الأمونيا": "ammonia", "ammonia": "ammonia", "nh3": "ammonia",
    "ثاني اكسيد الكربون": "co2", "co2": "co2", "carbon dioxide": "co2",
    "اكسجين": "oxygen", "الأكسجين": "oxygen", "oxygen": "oxygen", "o2": "oxygen",
    "هيدروجين": "hydrogen", "الهيدروجين": "hydrogen", "hydrogen": "hydrogen", "h2": "hydrogen",
    "ايثانول": "ethanol", "الإيثانول": "ethanol", "ethanol": "ethanol", "c2h5oh": "ethanol",
    "بنزين": "benzene", "البنزين": "benzene", "benzene": "benzene", "c6h6": "benzene",
    "جلوكوز": "glucose", "الجلوكوز": "glucose", "glucose": "glucose",
    "حمض الهيدروكلوريك": "hcl", "hcl": "hcl",
    "حمض الكبريتيك": "sulfuric", "h2so4": "sulfuric",
    "هيدروكسيد الصوديوم": "naoh", "naoh": "naoh",
    "ملح الطعام": "nacl", "كلوريد الصوديوم": "nacl", "nacl": "nacl",
    "كافيين": "caffeine", "الكافيين": "caffeine", "caffeine": "caffeine",
    "اسبرين": "aspirin", "الأسبرين": "aspirin", "aspirin": "aspirin",
    "اسيتون": "acetone", "الأسيتون": "acetone", "acetone": "acetone",
    "حمض الاسيتيك": "acetic", "خل": "acetic", "acetic acid": "acetic",
    "بروبان": "propane", "البروبان": "propane", "propane": "propane",
    "بيوتان": "butane", "البيوتان": "butane", "butane": "butane",
    "ايثيلين": "ethylene", "ethylene": "ethylene", "ethene": "ethylene",
    "نيتروجين": "nitrogen", "النيتروجين": "nitrogen", "nitrogen": "nitrogen", "n2": "nitrogen",
    "اوزون": "ozone", "الأوزون": "ozone", "ozone": "ozone", "o3": "ozone",
    "فوق اكسيد الهيدروجين": "h2o2", "h2o2": "h2o2",
    "جليسين": "glycine", "glycine": "glycine",
    "يوريا": "urea", "اليوريا": "urea", "urea": "urea",
    "فيتامين c": "vitaminc", "فيتامين سي": "vitaminc", "vitamin c": "vitaminc",
    "ثاني اكسيد الكبريت": "so2", "so2": "so2",
    "سيانيد الهيدروجين": "hcn", "hcn": "hcn",
    "فورمالدهيد": "formaldehyde", "formaldehyde": "formaldehyde",
    "ميثانول": "methanol", "الميثانول": "methanol", "methanol": "methanol",
}


def _norm(text: str) -> str:
    out = str(text or "").strip().lower()
    for source, target in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ى", "ي"), ("ة", "ه")):
        out = out.replace(source, target)
    return " ".join(out.split())


def find_molecule(text: str) -> dict[str, Any] | None:
    """The library entry for a name, a formula, or a SMILES string he typed."""
    key = _norm(text)
    if not key:
        return None
    if key in ALIASES:
        return molecule_payload(ALIASES[key])
    for name, entry in MOLECULES.items():
        if key == _norm(entry["name_en"]) or key == _norm(entry["name_ar"]) or key == _norm(entry["formula"]):
            return molecule_payload(name)
    # A SMILES string: let RDKit in the browser be the judge, but only if it looks
    # like one, so a sentence never gets treated as a molecule.
    if re.fullmatch(r"[A-Za-z0-9@+\-\[\]\(\)=#$:/\\.%]+", text.strip()) and any(
        token in text for token in ("C", "N", "O", "S", "c", "n", "o")
    ) and len(text.strip()) <= 120:
        return {
            "key": "custom",
            "name_ar": text.strip(),
            "name_en": text.strip(),
            "smiles": text.strip(),
            "formula": "",
            "note": "SMILES من عندك",
            "source": "smiles",
        }
    return None


def molecule_payload(key: str) -> dict[str, Any]:
    entry = MOLECULES[key]
    try:
        mass = molar_mass(entry["formula"])
        counts = parse_formula(entry["formula"])
    except ValueError:
        mass = 0.0
        counts = {}
    return {
        "key": key,
        "name_ar": entry["name_ar"],
        "name_en": entry["name_en"],
        "smiles": entry["smiles"],
        "formula": entry["formula"],
        "molar_mass": mass,
        "elements": counts,
        "note": entry.get("note", ""),
        "source": "library",
    }


def library() -> list[dict[str, Any]]:
    return [molecule_payload(key) for key in MOLECULES]
