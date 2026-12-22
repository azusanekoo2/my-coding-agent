"""Skills 按需加载模块：启动时只注入目录清单，需要时通过 load_skill 读取全文。"""

from dataclasses import dataclass
from pathlib import Path

DEFAULT_GLOBAL_SKILLS_DIR = Path.home() / ".my_coding_agent" / "skills"


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    path: Path


def _parse_skill_file(path: Path) -> Skill:
    """解析 SKILL.md 顶部的极简 frontmatter（纯标准库，不依赖 PyYAML）。"""
    text = path.read_text(encoding="utf-8")
    name = path.parent.name
    description = ""

    lines = text.splitlines()
    body_start = 0
    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                body_start = idx + 1
                break
            if ":" in lines[idx]:
                key, value = lines[idx].split(":", 1)
                key = key.strip().lower()
                value = value.strip().strip('"').strip("'")
                if key == "name" and value:
                    name = value
                elif key == "description" and value:
                    description = value

    if not description:
        for line in lines[body_start:]:
            stripped = line.strip().lstrip("#").strip()
            if stripped:
                description = stripped[:120]
                break

    return Skill(name=name, description=description or "（无简介）", path=path)


def discover_skills(
    workspace: Path,
    global_dir: Path = DEFAULT_GLOBAL_SKILLS_DIR,
) -> dict[str, Skill]:
    """扫描全局与工作区 .skills 目录，同名技能由工作区本地覆盖全局。"""
    skills: dict[str, Skill] = {}
    search_roots = [global_dir, workspace.resolve() / ".skills"]

    for root in search_roots:
        if not root.is_dir():
            continue
        for entry in sorted(root.iterdir(), key=lambda p: p.name):
            skill_md = entry / "SKILL.md"
            if entry.is_dir() and skill_md.is_file():
                try:
                    skill = _parse_skill_file(skill_md)
                except OSError:
                    continue
                skills[skill.name] = skill
    return skills


def build_skills_section(
    workspace: Path,
    global_dir: Path = DEFAULT_GLOBAL_SKILLS_DIR,
) -> str:
    """生成注入 System Prompt 的极简技能目录（不含正文，省 token 且稳定）。"""
    skills = discover_skills(workspace, global_dir=global_dir)
    if not skills:
        return ""
    lines = ["\n可用技能（仅在任务匹配时调用 load_skill 按需加载详细说明）："]
    for skill in skills.values():
        lines.append(f"- {skill.name}: {skill.description}")
    return "\n".join(lines) + "\n"


def load_skill_content(
    workspace: Path,
    name: str,
    global_dir: Path = DEFAULT_GLOBAL_SKILLS_DIR,
) -> str:
    """按名称读取对应 SKILL.md 的完整正文。"""
    skills = discover_skills(workspace, global_dir=global_dir)
    skill = skills.get(name)
    if skill is None:
        available = ", ".join(skills.keys()) or "（无可用技能）"
        return f"Error: 未找到技能 '{name}'。当前可用技能: {available}"
    return skill.path.read_text(encoding="utf-8")
