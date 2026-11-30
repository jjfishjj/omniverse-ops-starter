from __future__ import annotations

from urllib.parse import urlparse


PACKAGE_FILES = (
    ("usd/runtime/live_session.usda", "live_session.usda"),
    ("usd/scenarios/dynamic_stress.usda", "../scenarios/dynamic_stress.usda"),
    ("usd/root/airport_collaboration.usda", "../root/airport_collaboration.usda"),
    ("usd/root/airport.usda", "../root/airport.usda"),
    ("usd/assets/aircraft.usda", "../assets/aircraft.usda"),
    ("usd/assets/gates.usda", "../assets/gates.usda"),
    ("usd/assets/infrastructure.usda", "../assets/infrastructure.usda"),
    ("usd/assets/vehicles.usda", "../assets/vehicles.usda"),
    ("usd/departments/facilities.usda", "../departments/facilities.usda"),
    ("usd/departments/ground_services.usda", "../departments/ground_services.usda"),
    ("usd/departments/operations.usda", "../departments/operations.usda"),
    ("usd/departments/management.usda", "../departments/management.usda"),
)


def validate_nucleus_url(url):
    value = (url or "").strip()
    parsed = urlparse(value)
    if parsed.scheme != "omniverse":
        raise ValueError("Nucleus URL must start with omniverse://")
    if not parsed.netloc:
        raise ValueError("Nucleus URL must include a server host")
    if not parsed.path.lower().endswith((".usd", ".usda", ".usdc")):
        raise ValueError("Nucleus target must be a USD file URL")
    return value


def package_manifest(project_root):
    return [(project_root / source, relative_target) for source, relative_target in PACKAGE_FILES]
