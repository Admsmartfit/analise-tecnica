"""Installed vs available version (git) and the in-app "update now" action used by the dashboard and CLI."""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # src/ts/app/version.py -> repository root
# Same pattern as $autoData in deploy/scripts/update.ps1: data files the system itself writes on this machine.
AUTO_DATA = re.compile(r"^(config/universe/ibx100_[^/]+\.csv|config/corporate_actions\.csv)$")

UPDATE_EXIT_CODES = {
    0: "Atualizado (ou já estava na última versão).",
    1: "Atualização abortada: há arquivos versionados modificados nesta máquina.",
    2: "A nova versão falhou nos testes: o sistema foi mantido na versão anterior (rollback).",
    3: "Erro durante a atualização (veja logs/update-*.log).",
    4: "Uma rotina (EOD/preopen/backup) está rodando agora. Tente de novo em alguns minutos.",
}


def explain_git_error(text: str) -> str:
    """Plain-Portuguese cause for the usual git failures on the trading PC."""
    t = text.lower()
    if "dubious ownership" in t or "safe.directory" in t:
        return "o Git recusou a pasta por 'propriedade duvidosa' (instalada por outro usuário/administrador)"
    if "could not resolve host" in t or "unable to access" in t and "resolve" in t:
        return "sem internet (o computador não encontrou o github.com)"
    if "failed to connect" in t or "connection timed out" in t or "timed out" in t:
        return "a conexão com o GitHub não respondeu (internet lenta, firewall ou proxy)"
    if "authentication failed" in t or "could not read username" in t or "terminal prompts disabled" in t:
        return "o GitHub pediu login (repositório privado sem credencial salva neste PC)"
    if "repository not found" in t:
        return "repositório não encontrado (endereço errado ou sem permissão)"
    if "not a git repository" in t:
        return "a pasta da instalação não é um repositório git"
    return text.strip().splitlines()[-1][:300] if text.strip() else "erro desconhecido do git"


def _git(args: list[str], root: Path = ROOT, timeout: float = 30.0) -> str:
    # safe.directory: the installer may have created the folder as another user/admin -> "dubious ownership".
    # GIT_TERMINAL_PROMPT=0: never hang on an invisible password prompt (the terminal has no console).
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    cmd = ["git", "-c", f"safe.directory={Path(root).resolve().as_posix()}", *args]
    try:
        out = subprocess.run(cmd, cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
                             timeout=timeout, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError as e:
        raise OSError("o Git não está instalado (ou não está no PATH) neste computador") from e
    except subprocess.TimeoutExpired as e:
        raise OSError("o GitHub demorou demais para responder (internet lenta ou bloqueada)") from e
    if out.returncode != 0:
        raise OSError(explain_git_error(out.stderr or out.stdout))
    return out.stdout.strip()


@dataclass
class VersionInfo:
    installed: str | None
    installed_date: str | None
    available: str | None
    branch: str
    pending: list[str]
    error: str | None = None
    modified: list[str] | None = None  # tracked files changed on this machine (update.ps1 refuses to run)
    data_files: list[str] | None = None  # machine-written data files: replaced by the GitHub copy (backed up)

    @property
    def update_available(self) -> bool:
        return bool(self.installed and self.available and self.installed != self.available)


def check_version(root: Path = ROOT, branch: str = "main", fetch: bool = True) -> VersionInfo:
    """Compare HEAD with origin/<branch>. ``pending`` lists the commit subjects that would be installed."""
    try:
        head = _git(["rev-parse", "HEAD"], root)
        head_date = _git(["log", "-1", "--format=%cd", "--date=format:%d/%m/%Y %H:%M"], root)
        if fetch:
            _git(["fetch", "--quiet", "origin", branch], root, timeout=60)
        remote = _git(["rev-parse", f"origin/{branch}"], root)
        pending = _git(["log", "--format=%h %s", f"HEAD..origin/{branch}"], root).splitlines() if remote != head else []
        changed = [ln[3:].strip('"') for ln in _git(["status", "--porcelain", "--untracked-files=no"], root).splitlines()
                   if ln.strip()]
        data = [f for f in changed if AUTO_DATA.match(f)]
        return VersionInfo(head, head_date, remote, branch, pending,
                           modified=[f for f in changed if f not in data], data_files=data)
    except (OSError, subprocess.SubprocessError) as e:
        return VersionInfo(None, None, None, branch, [], error=str(e))


def run_update(root: Path = ROOT, branch: str = "main", timeout: float = 1200.0) -> tuple[int, str]:
    """Run deploy/scripts/update.ps1 now (ignoring the time window; still honours the routines' lock)."""
    script = root / "deploy" / "scripts" / "update.ps1"
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script),
         "-Root", str(root), "-Branch", branch, "-Force"],
        cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return proc.returncode, UPDATE_EXIT_CODES.get(proc.returncode, f"Código {proc.returncode}")
