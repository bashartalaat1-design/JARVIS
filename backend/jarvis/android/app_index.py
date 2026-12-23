"""Find a phone app by the name he says, then say which package it picked.

The lookup used to compare the Arabic word he said against package ids, so
«افتح واتساب» matched nothing and the answer listed system packages. A package id
is English, lower-case and full of dots; his word is Arabic and shorter. This module
sits in between: a catalog of the apps on his phone (app_catalog.py, built from his
own `pm list packages -3`), the names he actually says for each, a fuzzy pass for the
spellings the catalog misses, and a refusal that lists the apps he installed rather
than the ones the manufacturer shipped.

Order of answers: the exact package id, then a name, then a near-miss. Labels come
from the catalog, not from the APK: reading a label off the device needs aapt and an
APK pull, and the catalog is what makes «واتساب» work in the first place.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Iterable, Sequence

from jarvis.android.app_catalog import CATALOG
from jarvis.devices.arabic import normalize, variants

FUZZY_FLOOR = 0.74
FUZZY_TIE = 0.04
MAX_LISTED_APPS = 25


@dataclass(frozen=True)
class AppSpec:
    label: str
    aliases: tuple[str, ...]
    packages: tuple[str, ...]


def _specs() -> tuple[AppSpec, ...]:
    specs: list[AppSpec] = []
    for package, label, extra in CATALOG:
        aliases = (label, *extra)
        specs.append(AppSpec(label=label, aliases=tuple(dict.fromkeys(aliases)), packages=(package,)))
    return tuple(specs)


APPS: tuple[AppSpec, ...] = _specs()

_ALIAS_INDEX: dict[str, list[AppSpec]] = {}
for _spec in APPS:
    for _alias in _spec.aliases:
        for _form in {normalize(_alias), *variants(normalize(_alias))}:
            if _form:
                _ALIAS_INDEX.setdefault(_form, []).append(_spec)

_BY_PACKAGE: dict[str, AppSpec] = {spec.packages[0]: spec for spec in APPS}


@dataclass(frozen=True)
class Resolution:
    status: str  # ok | not_installed | ambiguous | not_found
    package: str | None = None
    label: str = ""
    candidates: tuple[str, ...] = ()
    how: str = ""  # package | exact | fuzzy | listed

    def public(self) -> dict[str, object]:
        return {
            "status": self.status,
            "package": self.package,
            "label": self.label,
            "candidates": list(self.candidates),
            "how": self.how,
        }


def parse_package_list(text: str) -> list[str]:
    """`pm list packages` rows: 'package:com.whatsapp'. Keeps the order the phone gave."""
    packages: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line.startswith("package:"):
            continue
        name = line.split("package:", 1)[1].strip()
        if name and name not in packages:
            packages.append(name)
    return packages


def _pick(specs: Sequence[AppSpec], installed: set[str]) -> list[str]:
    """The installed package for each spec, in the order the specs came."""
    found: list[str] = []
    for spec in specs:
        for package in spec.packages:
            if package in installed:
                found.append(package)
                break
    return found


def _fuzzy(name: str, installed: Sequence[str]) -> list[tuple[float, AppSpec]]:
    """Spellings the catalog misses: «انستقرام» typed «انستجرام», or «whatsap»."""
    scored: list[tuple[float, AppSpec]] = []
    for alias, specs in _ALIAS_INDEX.items():
        ratio = SequenceMatcher(None, name, alias).ratio()
        if ratio >= FUZZY_FLOOR:
            scored.append((ratio, specs[0]))
    for package in installed:
        tokens = [part for part in re.split(r"[._]", package.lower()) if len(part) > 2]
        ratio = max((SequenceMatcher(None, name, token).ratio() for token in tokens), default=0.0)
        if ratio >= FUZZY_FLOOR:
            spec = _BY_PACKAGE.get(package) or AppSpec(package, (), (package,))
            scored.append((ratio, spec))
    scored.sort(key=lambda item: item[0], reverse=True)
    return scored


def resolve(name: str, installed: Sequence[str]) -> Resolution:
    """One app, or an honest refusal that lists what he actually has."""
    present = set(installed)
    by_lower = {package.lower(): package for package in installed}
    raw = (name or "").strip().lower()

    # 1. He typed the package id itself, or a word from it.
    exact = by_lower.get(raw)
    if exact is not None:
        spec = _BY_PACKAGE.get(exact)
        return Resolution(
            status="ok", package=exact, label=spec.label if spec else exact, how="package"
        )

    cleaned = normalize(name)
    if not cleaned:
        return Resolution(status="not_found", how="listed")

    # 2. A name the catalog knows.
    for form in variants(cleaned):
        specs = _ALIAS_INDEX.get(form)
        if not specs:
            continue
        packages = _pick(specs, present)
        if len(set(packages)) == 1:
            return Resolution(status="ok", package=packages[0], label=specs[0].label, how="exact")
        if len(set(packages)) > 1:
            return Resolution(status="ambiguous", candidates=tuple(sorted(set(packages))))
        known = [p for spec in specs for p in spec.packages]
        return Resolution(
            status="not_installed",
            label=specs[0].label,
            candidates=tuple(dict.fromkeys(known)),
            how="exact",
        )

    # 3. A near-miss.
    scored = _fuzzy(cleaned, installed)
    if scored:
        best_ratio, best_spec = scored[0]
        close = [spec for ratio, spec in scored if best_ratio - ratio <= FUZZY_TIE]
        packages = _pick(close, present)
        if len(set(packages)) == 1:
            return Resolution(
                status="ok", package=packages[0], label=best_spec.label, how="fuzzy"
            )
        if len(set(packages)) > 1:
            return Resolution(status="ambiguous", candidates=tuple(sorted(set(packages))))

    return Resolution(status="not_found", how="listed")


# ------------------------------------------------------------------- launching


@dataclass(frozen=True)
class Launch:
    ok: bool
    package: str
    method: str = ""  # monkey | am_start
    component: str = ""
    detail: str = ""

    def public(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "package": self.package,
            "method": self.method,
            "component": self.component,
        }


_MONKEY_FAILED = ("no activities found", "aborted", "** monkey aborted")


def launch(adb, serial: str, package: str) -> Launch:
    """Open the app and report the package that was opened, not the word he said."""
    monkey = adb.shell(
        serial, "monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1"
    )
    output = f"{monkey.stdout}\n{monkey.stderr}".lower()
    if monkey.ok and not any(marker in output for marker in _MONKEY_FAILED):
        return Launch(ok=True, package=package, method="monkey")

    resolved = adb.shell(serial, "cmd", "package", "resolve-activity", "--brief", package)
    component = ""
    if resolved.ok:
        for line in (resolved.stdout or "").splitlines():
            line = line.strip()
            if "/" in line and " " not in line:
                component = line
    if not component:
        return Launch(
            ok=False,
            package=package,
            detail=(monkey.stderr or monkey.stdout or "مفيش activity تفتح التطبيق.").strip()[:300],
        )

    started = adb.shell(serial, "am", "start", "-n", component)
    if started.ok and "error" not in (started.stdout or "").lower():
        return Launch(ok=True, package=package, method="am_start", component=component)
    return Launch(
        ok=False,
        package=package,
        method="am_start",
        component=component,
        detail=(started.stderr or started.stdout).strip()[:300],
    )


# -------------------------------------------------------------------- sentences


def describe(resolution: Resolution, installed: Sequence[str] | None = None) -> str:
    """Name the package that was picked, so he can see what it chose."""
    if resolution.status == "ok":
        return f"فتحت {resolution.label} ({resolution.package})."
    if resolution.status == "not_installed":
        packages = "، ".join(resolution.candidates[:4])
        return f"{resolution.label} مش متثبت على التلفون (بيدور على {packages})."
    if resolution.status == "ambiguous":
        names = "، ".join(resolution.candidates)
        return f"فيه أكتر من تطبيق ينفع: {names}. قوللي أنهي واحد."
    listed = list(installed or [])
    if listed:
        return f"مالقيتش التطبيق ده. اللي متثبت عندك: {describe_installed(listed)}"
    return "مالقيتش التطبيق ده، ومش قادر أقرا قايمة التطبيقات من التلفون."


def label_for(package: str) -> str:
    """The name shown for an installed package, when the catalog knows it."""
    spec = _BY_PACKAGE.get(package)
    return spec.label if spec else package


def describe_installed(installed: Iterable[str], limit: int = MAX_LISTED_APPS) -> str:
    """His own apps, by name, not by package id."""
    names: list[str] = []
    for package in installed:
        name = label_for(package)
        if name not in names:
            names.append(name)
    if not names:
        return "مفيش تطبيقات متثبتة ظاهرة."
    shown = "، ".join(names[:limit])
    more = "" if len(names) <= limit else f" وكمان {len(names) - limit}."
    return f"{shown}.{more}"
