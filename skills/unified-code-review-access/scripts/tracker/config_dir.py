"""
config_dir() — find the right writable config directory on this machine.

On Qualcomm machines $HOME is /usr2/<user>/ (quota-limited NFS).
The actual workspace is /local/mnt/workspace/<user>/ which has plenty of space.
We prefer that over $HOME so .config/ucra/ survives pip installs and large repos.
"""
from __future__ import annotations
import os
from pathlib import Path


def config_dir() -> Path:
    """
    Return the writable base dir for ucra config (~/.config/ucra equivalent).

    Priority:
      1. $UCRA_CONFIG_DIR env override (for testing or unusual setups)
      2. /local/mnt/workspace/$USER/.config/ucra  (Qualcomm workspace)
      3. /local/mnt/workspace2/$USER/.config/ucra
      4. /scratch/$USER/.config/ucra
      5. $HOME/.config/ucra                        (standard fallback)
    """
    override = os.environ.get("UCRA_CONFIG_DIR")
    if override:
        return Path(override)

    user = os.environ.get("USER", "")
    if user:
        for base in [
            Path(f"/local/mnt/workspace/{user}"),
            Path(f"/local/mnt/workspace2/{user}"),
            Path(f"/scratch/{user}"),
        ]:
            if base.is_dir():
                return base / ".config" / "ucra"

    return Path.home() / ".config" / "ucra"


def ensure_config_dir() -> Path:
    """Create and return the config dir with secure permissions."""
    d = config_dir()
    d.mkdir(parents=True, exist_ok=True)
    d.chmod(0o700)
    return d
