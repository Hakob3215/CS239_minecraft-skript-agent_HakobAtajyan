import os
from pathlib import Path


_PACKAGE_ROOT = Path(__file__).resolve().parents[1]
_PROJECT_CANDIDATES = (
    Path(__file__).resolve().parents[2],
    _PACKAGE_ROOT,
)
PROJECT_ROOT = next(
    (candidate for candidate in _PROJECT_CANDIDATES if (candidate / "data").exists()),
    _PACKAGE_ROOT,
)
REPO_ROOT = PROJECT_ROOT.parent
POLICY_PATH = (
    REPO_ROOT / "policy.md"
    if (REPO_ROOT / "policy.md").exists()
    else PROJECT_ROOT / "policy.md"
)
MC_SERVER_DIR = Path(
    os.getenv("MC_SERVER_DIR", str(REPO_ROOT / "mc_server"))
)
DATA_DIR = PROJECT_ROOT / "data"
TRACES_DIR = PROJECT_ROOT / "traces"
SCRIPTS_ROOT = MC_SERVER_DIR / "plugins" / "Skript" / "scripts"
LOG_PATH = MC_SERVER_DIR / "logs" / "latest.log"
OPS_PATH = MC_SERVER_DIR / "ops.json"


def get_mc_server_dir() -> Path:
    """Returns the active Minecraft server root, honoring runtime MC_SERVER_DIR overrides."""
    env_dir = os.getenv("MC_SERVER_DIR")
    return Path(env_dir) if env_dir else MC_SERVER_DIR


def get_scripts_root() -> Path:
    """Returns the active Skript scripts directory."""
    env_scripts = os.getenv("SKRIPT_SCRIPTS_DIR")
    if env_scripts:
        return Path(env_scripts)
    if os.getenv("MC_SERVER_DIR"):
        return get_mc_server_dir() / "plugins" / "Skript" / "scripts"
    return SCRIPTS_ROOT


def get_ops_path() -> Path:
    """Returns the active ops.json path."""
    if os.getenv("MC_SERVER_DIR"):
        return get_mc_server_dir() / "ops.json"
    return OPS_PATH
