from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .config import SKILLS_DIR, load_config, save_config


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", text, flags=re.DOTALL)
    if not m:
        return {}, text
    meta: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip('"').strip("'")
    return meta, m.group(2).strip()


def list_skills() -> list[dict[str, Any]]:
    cfg = load_config()
    enabled_list = cfg.get("enabled_skills", [])
    skills: list[dict[str, Any]] = []
    if not SKILLS_DIR.exists():
        return skills

    for skill_dir in sorted(SKILLS_DIR.iterdir()):
        if not skill_dir.is_dir():
            continue
        md_file = skill_dir / "SKILL.md"
        if not md_file.exists():
            continue
        raw = md_file.read_text(encoding="utf-8", errors="replace")
        meta, body = _parse_frontmatter(raw)
        name = meta.get("name") or skill_dir.name
        desc = meta.get("description") or (body.splitlines()[0] if body else "Skill local")
        enabled = (len(enabled_list) == 0) or (skill_dir.name in enabled_list)
        skills.append(
            {
                "id": skill_dir.name,
                "name": name,
                "description": desc,
                "path": str(md_file),
                "enabled": enabled,
                "content": raw,
            }
        )
    return skills


def read_skill(skill_id: str) -> str | None:
    md_file = SKILLS_DIR / skill_id / "SKILL.md"
    if not md_file.exists():
        return None
    return md_file.read_text(encoding="utf-8", errors="replace")


def create_skill(skill_id: str, name: str, description: str, instructions: str) -> dict[str, Any]:
    safe_id = re.sub(r"[^a-zA-Z0-9_-]+", "-", skill_id.strip().lower()).strip("-") or "custom-skill"
    folder = SKILLS_DIR / safe_id
    folder.mkdir(parents=True, exist_ok=True)
    md = f"---\nname: {name}\ndescription: {description}\n---\n\n{instructions.strip()}\n"
    (folder / "SKILL.md").write_text(md, encoding="utf-8")
    return {"id": safe_id, "name": name, "description": description, "path": str(folder / "SKILL.md")}


def toggle_skill(skill_id: str, enabled: bool) -> list[dict[str, Any]]:
    all_skills = list_skills()
    cfg = load_config()
    current = set(cfg.get("enabled_skills", []))
    if not current:
        current = {s["id"] for s in all_skills}
    if enabled:
        current.add(skill_id)
    else:
        current.discard(skill_id)
    save_config({"enabled_skills": sorted(current)})
    return list_skills()


def build_skills_prompt_section() -> str:
    active = [s for s in list_skills() if s["enabled"]]
    if not active:
        return ""
    lines = ["## Skills Disponíveis (use `read_skill` quando precisar do guia completo):"]
    for s in active:
        lines.append(f"- **{s['id']}** ({s['name']}): {s['description']}")
    return "\n".join(lines)
