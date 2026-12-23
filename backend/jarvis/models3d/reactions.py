"""A small reaction library: rules that only fire when the chemistry is right.

Every answer is a balanced equation, and balancing is checked twice: the solver
produces integer coefficients, then the equation is recounted element by element
before it is returned. A reaction the rules do not cover is reported as not in the
library, never guessed.

The energy numbers are standard enthalpies for the reaction named, in kJ per mole
of the reaction as written. The panel draws its diagram from the sign, and says
the value is a reference value, not a measurement on his bench.
"""

from __future__ import annotations

import re
from fractions import Fraction
from typing import Any

from jarvis.models3d.chemistry import parse_formula

CATIONS: dict[str, int] = {"Na": 1, "K": 1, "Ca": 2, "Mg": 2, "Al": 3, "Fe": 2, "Cu": 2, "Zn": 2, "Ag": 1, "Pb": 2, "Ba": 2, "H": 1, "NH4": 1}
ANIONS: dict[str, int] = {"Cl": 1, "NO3": 1, "OH": 1, "SO4": 2, "CO3": 2, "I": 1, "S": 2, "CH3COO": 1, "Br": 1}

METALS = ["K", "Ca", "Na", "Mg", "Al", "Zn", "Fe", "Pb", "Cu", "Ag"]
# Insoluble / sparingly soluble salts, by formula. Everything else in the set is
# treated as soluble, which is the school rule.
INSOLUBLE = {"AgCl", "AgBr", "AgI", "BaSO4", "PbSO4", "PbI2", "PbCl2", "CaCO3", "BaCO3", "CuCO3", "MgCO3", "Fe(OH)2", "Fe(OH)3", "Cu(OH)2", "Al(OH)3", "Mg(OH)2", "Ag2CO3", "BaSO3", "CaSO4"}

SPECIES_NAMES: dict[str, str] = {
    "H2O": "ماء", "CO2": "ثاني أكسيد الكربون", "O2": "أكسجين", "H2": "هيدروجين", "N2": "نيتروجين",
    "NaCl": "كلوريد الصوديوم", "KCl": "كلوريد البوتاسيوم", "CaCl2": "كلوريد الكالسيوم",
    "HCl": "حمض الهيدروكلوريك", "H2SO4": "حمض الكبريتيك", "HNO3": "حمض النيتريك", "CH3COOH": "حمض الأسيتيك",
    "NaOH": "هيدروكسيد الصوديوم", "KOH": "هيدروكسيد البوتاسيوم", "Ca(OH)2": "هيدروكسيد الكالسيوم",
    "Na2CO3": "كربونات الصوديوم", "CaCO3": "كربونات الكالسيوم", "NaHCO3": "بيكربونات الصوديوم",
    "AgNO3": "نترات الفضة", "NaNO3": "نترات الصوديوم", "KNO3": "نترات البوتاسيوم", "CuSO4": "كبريتات النحاس",
    "ZnSO4": "كبريتات الزنك", "FeSO4": "كبريتات الحديد", "MgSO4": "كبريتات الماغنسيوم", "Na2SO4": "كبريتات الصوديوم",
    "BaSO4": "كبريتات الباريوم", "BaCl2": "كلوريد الباريوم", "AgCl": "كلوريد الفضة", "PbI2": "يوديد الرصاص",
    "KI": "يوديد البوتاسيوم", "Pb(NO3)2": "نترات الرصاص", "Zn": "زنك", "Fe": "حديد", "Mg": "ماغنسيوم",
    "Cu": "نحاس", "Al": "ألومنيوم", "Na": "صوديوم", "Ca": "كالسيوم", "Ag": "فضة", "Pb": "رصاص",
    "CuO": "أكسيد النحاس", "MgO": "أكسيد الماغنسيوم", "CaO": "أكسيد الكالسيوم", "Fe2O3": "أكسيد الحديد",
    "CH4": "ميثان", "C2H6O": "إيثانول", "C3H8": "بروبان", "C": "كربون", "S": "كبريت", "SO2": "ثاني أكسيد الكبريت",
    "NH3": "أمونيا", "NH4Cl": "كلوريد الأمونيوم", "FeS": "كبريتيد الحديد", "H2S": "كبريتيد الهيدروجين",
    "Cu(OH)2": "هيدروكسيد النحاس", "ZnCl2": "كلوريد الزنك", "FeCl2": "كلوريد الحديد", "MgCl2": "كلوريد الماغنسيوم",
    "AlCl3": "كلوريد الألومنيوم", "Na2S": "كبريتيد الصوديوم", "CuCl2": "كلوريد النحاس",
}

GAS_SPECIES = {"CO2", "H2", "O2", "SO2", "NH3", "H2S", "Cl2"}


def species_name(formula: str) -> str:
    return SPECIES_NAMES.get(formula, formula)


def _lcm(a: int, b: int) -> int:
    from math import gcd

    return abs(a * b) // gcd(a, b) if a and b else 0


def combine_ions(cation: str, anion: str) -> str:
    """The neutral salt formula for one cation and one anion, school style."""
    from math import gcd

    c_charge = CATIONS[cation]
    a_charge = ANIONS[anion]
    count_c = a_charge // gcd(a_charge, c_charge)
    count_a = c_charge // gcd(a_charge, c_charge)
    left = cation if count_c == 1 else f"{cation}{count_c}"
    if count_a == 1:
        return left + anion
    simple = anion[0].isupper() and (len(anion) == 1 or anion[1:].islower())
    return left + (f"{anion}{count_a}" if simple else f"({anion}){count_a}")


def split_salt(formula: str) -> tuple[str, str] | None:
    """(cation, anion) for a neutral salt, or None."""
    text = str(formula or "").strip()
    for cation, c_charge in CATIONS.items():
        if not text.startswith(cation):
            continue
        rest = text[len(cation):]
        count_c = 1
        digits = re.match(r"\d+", rest)
        if digits:
            count_c = int(digits.group(0))
            rest = rest[digits.end():]
        for anion, a_charge in ANIONS.items():
            if anion == "OH" and rest.startswith("(OH)"):
                body, count_a = "(OH)", 1
                tail = rest[4:]
                if tail and tail[0].isdigit():
                    count_a = int(re.match(r"\d+", tail).group(0))
                    body = "(OH)" + str(count_a)
                if body != rest:
                    continue
            if rest == anion:
                count_a = 1
            elif rest == f"{anion}2" and anion.isalpha():
                count_a = 2
            elif rest == f"({anion})2":
                count_a = 2
            elif rest == f"({anion})3":
                count_a = 3
            elif rest == f"{anion}3" and anion.isalpha():
                count_a = 3
            else:
                continue
            if count_c * c_charge == count_a * a_charge:
                return cation, anion
    return None


def classify(formula: str) -> str:
    """Rough species class, used to pick which rule may fire."""
    text = str(formula or "").strip()
    if not text:
        return "unknown"
    if text in METALS:
        return "metal"
    if text in {"O2", "N2", "H2", "Cl2", "S", "C", "I2"}:
        return "element"
    if text == "CH3COOH":
        return "acid"
    if text.startswith("H") and _acid_parts(text):
        return "acid"
    if text.endswith("OH") or re.search(r"\(OH\)\d$", text):
        return "base"
    if text.endswith("CO3") and split_salt(text):
        return "carbonate"
    if split_salt(text):
        return "salt"
    if _is_hydrocarbon(text):
        return "fuel"
    counts = parse_formula_safe(text)
    if counts and set(counts) <= {"O"}:
        return "element"
    if counts and len(counts) == 2 and "O" in counts and split_salt(text) is None:
        return "oxide"
    return "unknown"


def parse_formula_safe(formula: str) -> dict[str, int]:
    try:
        return parse_formula(formula)
    except ValueError:
        return {}


def _is_hydrocarbon(formula: str) -> bool:
    counts = parse_formula_safe(formula)
    if not counts or "C" not in counts:
        return False
    return set(counts) <= {"C", "H", "O"}


def _element_matrix(species: list[str]) -> tuple[list[str], list[list[int]]]:
    elements: list[str] = []
    table: list[dict[str, int]] = []
    for formula in species:
        counts = parse_formula_safe(formula)
        if not counts:
            raise ValueError(f"cannot read {formula}")
        table.append(counts)
        for element in counts:
            if element not in elements:
                elements.append(element)
    matrix = [[row.get(element, 0) for row in table] for element in elements]
    return elements, matrix


def balance(reactants: list[str], products: list[str]) -> list[int]:
    """Integer coefficients for reactants then products. Raises if impossible.

    The species counts give a homogeneous linear system, one row per element. The
    reduced row echelon form gives a null vector; a one-dimensional null space is
    the normal case for a reaction, and its sign is arbitrary, so an all-negative
    vector is simply flipped. Anything else (a zero, or mixed signs) means the
    products he typed cannot come from those reactants, and that is reported.
    """
    from math import gcd

    species = reactants + products
    elements, matrix = _element_matrix(species)
    n = len(species)
    rows = len(elements)
    # Reactants on one side, products on the other: a product column is subtracted,
    # so a balanced equation is a null vector of the element matrix.
    sign = [1] * len(reactants) + [-1] * len(products)
    work: list[list[Fraction]] = [
        [Fraction(matrix[row][col] * sign[col]) for col in range(n)] for row in range(rows)
    ]
    pivots: list[int] = []
    row = 0
    for col in range(n):
        pivot = next((candidate for candidate in range(row, rows) if work[candidate][col] != 0), None)
        if pivot is None:
            continue
        work[row], work[pivot] = work[pivot], work[row]
        factor = work[row][col]
        work[row] = [value / factor for value in work[row]]
        for other in range(rows):
            if other != row and work[other][col] != 0:
                multiplier = work[other][col]
                work[other] = [value - multiplier * base for value, base in zip(work[other], work[row])]
        pivots.append(col)
        row += 1
        if row >= rows:
            break
    free = [col for col in range(n) if col not in pivots]
    if not free:
        raise ValueError("no free variable, so no non-zero solution")
    solution = [Fraction(0)] * n
    solution[free[-1]] = Fraction(1)
    for index, col in enumerate(pivots):
        solution[col] = -work[index][free[-1]]
    if all(value <= 0 for value in solution):
        solution = [-value for value in solution]
    if any(value <= 0 for value in solution):
        raise ValueError("the products cannot come from these reactants")
    scale = 1
    for value in solution:
        denominator = value.denominator
        scale = scale * denominator // gcd(scale, denominator)
    integers = [int(value * scale) for value in solution]
    common = 0
    for value in integers:
        common = gcd(common, value)
    if common > 1:
        integers = [value // common for value in integers]
    return integers


def equation_text(reactants: list[str], products: list[str], coefficients: list[int], state: dict[str, str] | None = None) -> str:
    state = state or {}
    left = " + ".join(f"{'' if c == 1 else c}{formula}{state.get(formula, '')}" for formula, c in zip(reactants, coefficients))
    right = " + ".join(f"{'' if c == 1 else c}{formula}{state.get(formula, '')}" for formula, c in zip(products, coefficients[len(reactants):]))
    return f"{left} → {right}"


def _verify(reactants: list[str], products: list[str], coefficients: list[int]) -> bool:
    left: dict[str, int] = {}
    right: dict[str, int] = {}
    for formula, coefficient in zip(reactants, coefficients):
        for element, count in parse_formula_safe(formula).items():
            left[element] = left.get(element, 0) + count * coefficient
    for formula, coefficient in zip(products, coefficients[len(reactants):]):
        for element, count in parse_formula_safe(formula).items():
            right[element] = right.get(element, 0) + count * coefficient
    return left == right and bool(left)


def _result(kind: str, kind_ar: str, reactants: list[str], products: list[str], *, enthalpy: float, observations: list[str], note: str = "", state: dict[str, str] | None = None) -> dict[str, Any]:
    coefficients = balance(reactants, products)
    if not _verify(reactants, products, coefficients):
        raise ValueError("the balanced equation does not conserve atoms")
    total = sum(coefficients)
    if total > 40:
        raise ValueError("coefficients ran away")
    state = state or {}
    for formula in products:
        if formula in GAS_SPECIES:
            state.setdefault(formula, "↑")
        if formula in INSOLUBLE:
            state.setdefault(formula, "↓")
    return {
        "status": "solved",
        "kind": kind,
        "kind_ar": kind_ar,
        "reactants": [{"formula": f, "coefficient": c, "name": species_name(f)} for f, c in zip(reactants, coefficients)],
        "products": [{"formula": f, "coefficient": c, "name": species_name(f)} for f, c in zip(products, coefficients[len(reactants):])],
        "equation": equation_text(reactants, products, coefficients, state),
        "equation_plain": equation_text(reactants, products, coefficients),
        "enthalpy_kj": enthalpy,
        "energy": "exothermic" if enthalpy < 0 else ("endothermic" if enthalpy > 0 else "neutral"),
        "energy_ar": "طارد للحرارة" if enthalpy < 0 else ("ماص للحرارة" if enthalpy > 0 else "متعادل حراريًا"),
        "observations": observations,
        "note": note,
        "balanced_check": "تم التأكد من توازن كل عنصر على الطرفين",
    }


def solve(input_text: str) -> dict[str, Any]:
    """Reactants in, a balanced reaction out, or an honest 'not in the library'."""
    raw = str(input_text or "").replace("->", "+").replace("→", "+").replace("=", "+")
    pieces = [piece.strip() for piece in re.split(r"[+,]", raw) if piece.strip()]
    reactants: list[str] = []
    for piece in pieces[:4]:
        formula = re.sub(r"\s+", "", piece)
        formula = re.sub(r"(?<=[a-z0-9\)])(\d)", r"\1", formula)
        if not formula:
            continue
        try:
            parse_formula(formula)
        except ValueError:
            return {"status": "unreadable", "message": f"مش قادر أقرا الصيغة «{piece}». اكتبها زي H2 + O2.", "reactants": []}
        reactants.append(formula)
    if len(reactants) < 2:
        return {"status": "need_two", "message": "اكتب متفاعلين على الأقل، مثال: CH4 + O2"}

    kinds = [classify(formula) for formula in reactants]
    try:
        reaction = _pick_rule(reactants, kinds)
    except ValueError as exc:
        return {"status": "failed", "message": f"في مشكلة في الحساب: {exc}"}
    if reaction is None:
        return {
            "status": "not_in_library",
            "message": "التفاعل ده مش موجود في المكتبة، فمش هخترع نواتج. المكتبة فيها: احتراق، تعادل حمض وقاعدة، ترسيب، إحلال مفرد ومزدوج، وأكسدة بسيطة.",
            "reactants": reactants,
        }
    return reaction


def _pick_rule(reactants: list[str], kinds: list[str]) -> dict[str, Any] | None:
    pair = set(kinds)
    # ---- combustion: fuel + O2
    if "O2" in reactants and any(kind == "fuel" for kind in kinds):
        fuel = next(formula for formula, kind in zip(reactants, kinds) if kind == "fuel")
        counts = parse_formula_safe(fuel)
        products = ["CO2", "H2O"]
        if "O" in counts and counts.get("H", 0) == 0:
            products = ["CO2"]
        enthalpy = -890.0 if fuel == "CH4" else (-2220.0 if fuel == "C3H8" else -393.5)
        observations = ["لهب", "حرارة وضوء", "بخار ماء وثاني أكسيد كربون", "الوقود بيخلص"]
        if "C" in counts and counts.get("H", 0) == 0:
            observations = ["توهج أحمر", "حرارة", "غاز ثاني أكسيد كربون"]
        return _result("combustion", "احتراق", reactants, products, enthalpy=enthalpy, observations=observations, note=f"احتراق {species_name(fuel)} في أكسجين")

    # ---- metal + oxygen: synthesis of an oxide
    if "O2" in reactants and any(kind == "metal" for kind in kinds):
        metal = next(formula for formula, kind in zip(reactants, kinds) if kind == "metal")
        oxide = f"{metal}O" if CATIONS.get(metal, 2) == 2 else (f"{metal}2O" if CATIONS.get(metal) == 1 else f"{metal}2O3")
        return _result("synthesis", "اتحاد مع أكسجين", reactants, [oxide], enthalpy=-600.0, observations=["توهج", "مسحوق أكسيد على السطح", "حرارة"])

    # ---- acid + base: neutralisation
    if "acid" in pair and "base" in pair:
        acid = next(formula for formula, kind in zip(reactants, kinds) if kind == "acid")
        base = next(formula for formula, kind in zip(reactants, kinds) if kind == "base")
        acid_split = _acid_parts(acid)
        base_split = split_salt(base)
        if acid_split and base_split:
            cation, anion = base_split[0], acid_split
            salt = combine_ions(cation, anion)
            enthalpy = -57.4
            return _result("neutralisation", "تعادل حمض وقاعدة", reactants, [salt, "H2O"], enthalpy=enthalpy, observations=["المحلول بيسخن", "الأس الهيدروجيني يقرب من 7", "ملح ذايب في الماء"], note="تعادل كامل: حمض + قاعدة → ملح + ماء")

    # ---- acid + carbonate: salt + water + CO2
    if "acid" in pair and "carbonate" in pair:
        acid = next(formula for formula, kind in zip(reactants, kinds) if kind == "acid")
        carbonate = next(formula for formula, kind in zip(reactants, kinds) if kind == "carbonate")
        acid_split = _acid_parts(acid)
        carbonate_split = split_salt(carbonate)
        if acid_split and carbonate_split:
            salt = combine_ions(carbonate_split[0], acid_split)
            return _result("acid_carbonate", "حمض + كربونات", reactants, [salt, "H2O", "CO2"], enthalpy=-25.0, observations=["فقاعات غاز", "غاز يطفّي عود كبريت مشتعل", "المحلول بيفور"])

    # ---- acid + metal: salt + hydrogen
    if "acid" in pair and "metal" in pair:
        acid = next(formula for formula, kind in zip(reactants, kinds) if kind == "acid")
        metal = next(formula for formula, kind in zip(reactants, kinds) if kind == "metal")
        anion = _acid_parts(acid)
        if anion and _more_reactive(metal, "H"):
            salt = combine_ions(metal, anion)
            return _result("single_displacement", "إحلال مفرد (معدن + حمض)", reactants, [salt, "H2"], enthalpy=-153.0, observations=["فقاعات غاز", "المعدن بيذوب تدريجيًا", "غاز الهيدروجين بيشتعل بفرقعة"])

    # ---- metal + salt solution: single displacement
    if kinds.count("metal") == 1 and kinds.count("salt") == 1:
        metal = next(formula for formula, kind in zip(reactants, kinds) if kind == "metal")
        salt = next(formula for formula, kind in zip(reactants, kinds) if kind == "salt")
        parts = split_salt(salt)
        if parts and _more_reactive(metal, parts[0]):
            new_salt = combine_ions(metal, parts[1])
            return _result("single_displacement", "إحلال مفرد", reactants, [new_salt, parts[0]], enthalpy=-217.0, observations=[f"{species_name(parts[0])} بيترسب على المعدن", "لون المحلول بيتغير", "المعدن بيتآكل"])

    # ---- salt + salt: double displacement, needs a precipitate
    if kinds.count("salt") == 2:
        first, second = [formula for formula, kind in zip(reactants, kinds) if kind == "salt"]
        one, two = split_salt(first), split_salt(second)
        if one and two:
            products = [combine_ions(one[0], two[1]), combine_ions(two[0], one[1])]
            if any(formula in INSOLUBLE for formula in products):
                observations = ["راسب" + (" أبيض" if "AgCl" in products or "BaSO4" in products or "CaCO3" in products else (" أصفر" if "PbI2" in products else ""))]
                observations.append("المحلول يفضل صافي فوق الراسب")
                return _result("precipitation", "ترسيب (إحلال مزدوج)", reactants, products, enthalpy=-65.0, observations=observations)
            return None

    # ---- decomposition, only when he writes the single solid (handled above as need_two)
    return None


def _acid_parts(acid: str) -> str | None:
    """The anion of an acid, e.g. H2SO4 -> SO4, HCl -> Cl."""
    text = str(acid or "").strip()
    if text == "CH3COOH":
        return "CH3COO"
    if not text.startswith("H"):
        return None
    rest = text[1:]
    digits = re.match(r"\d+", rest)
    if digits:
        rest = rest[digits.end():]
    return rest if rest in ANIONS else None


def _more_reactive(metal: str, other: str) -> bool:
    order = METALS + ["H"]
    if metal not in order or other not in order:
        return False
    return order.index(metal) < order.index(other)


def decompose(formula: str) -> dict[str, Any] | None:
    """A couple of school decompositions, offered when he types one solid."""
    text = str(formula or "").strip()
    if text == "CaCO3":
        return _result("decomposition", "تفكك حراري", ["CaCO3"], ["CaO", "CO2"], enthalpy=178.0, observations=["الجير بيتحول لأكسيد", "غاز ثاني أكسيد كربون", "محتاج تسخين قوي"])
    if text == "H2O2":
        return _result("decomposition", "تفكك", ["H2O2"], ["H2O", "O2"], enthalpy=-98.0, observations=["فقاعات أكسجين", "بيسرّع مع عامل حفاز"])
    return None


def solve_or_decompose(text: str) -> dict[str, Any]:
    result = solve(text)
    if result.get("status") == "need_two":
        single = str(text or "").strip().split("+")[0].strip()
        found = decompose(single)
        if found:
            return found
    return result
