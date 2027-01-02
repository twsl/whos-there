import argparse
from collections.abc import Iterable
from pathlib import Path
import re
import tomllib

Version = tuple[int, int]
VERSION_PATTERN = re.compile(r"\d+\.\d+")


def parse_version(value: str) -> Version:
    if VERSION_PATTERN.fullmatch(value) is None:
        raise ValueError(f"Invalid Python version: {value!r}")
    major, minor = value.split(".", 1)
    return int(major), int(minor)


def python_floor(root: Path) -> str:
    pyproject_path = root / "pyproject.toml"
    try:
        pyproject = tomllib.loads(pyproject_path.read_text())
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ValueError(f"Could not parse {pyproject_path}: {error}") from error

    requires_python = pyproject.get("project", {}).get("requires-python")
    if not isinstance(requires_python, str):
        raise TypeError("pyproject.toml project.requires-python must be a string")

    lower_bounds: list[Version] = []
    for clause in requires_python.split(","):
        clause = clause.strip()
        lower_match = re.fullmatch(r">=\s*(\d+\.\d+)(?:\.\d+)?", clause)
        compatible_match = re.fullmatch(r"~=\s*(\d+\.\d+)(?:\.\d+)?", clause)
        upper_match = re.fullmatch(r"(?:<|<=)\s*\d+\.\d+(?:\.\d+)?", clause)
        match = lower_match or compatible_match
        if match is not None:
            lower_bounds.append(parse_version(match.group(1)))
        elif upper_match is None:
            raise ValueError(f"Unsupported project.requires-python value: {requires_python!r}")

    if len(lower_bounds) != 1:
        raise ValueError(f"project.requires-python must contain one Python lower bound: {requires_python!r}")

    major, minor = lower_bounds[0]
    if major != 3:
        raise ValueError(f"Only Python 3 requires-python floors are supported: {requires_python!r}")
    return f"{major}.{minor}"


def write_if_changed(path: Path, content: str) -> bool:
    if path.read_text() == content:
        return False
    path.write_text(content)
    return True


def replace_toml_scalar(text: str, table: str, key: str, value: str) -> str:
    table_pattern = re.compile(rf"^\[{re.escape(table)}\]\s*(?:#.*)?$", re.MULTILINE)
    table_match = table_pattern.search(text)
    if table_match is None:
        return text

    next_table = re.search(r"^\[", text[table_match.end() :], re.MULTILINE)
    table_end = len(text) if next_table is None else table_match.end() + next_table.start()
    table_text = text[table_match.end() : table_end]
    value_pattern = re.compile(
        rf"^(?P<prefix>\s*{re.escape(key)}\s*=\s*)"
        r"(?P<quote>['\"])(?P<value>.*?)(?P=quote)"
        r"(?P<suffix>\s*(?:#.*?)?)(?P<newline>\r?\n?)$",
        re.MULTILINE,
    )
    value_match = value_pattern.search(table_text)
    if value_match is None:
        raise ValueError(f"Could not find {key!r} in [{table}]")

    replacement = (
        f"{value_match.group('prefix')}{value_match.group('quote')}{value}"
        f"{value_match.group('quote')}{value_match.group('suffix')}{value_match.group('newline')}"
    )
    updated_table = table_text[: value_match.start()] + replacement + table_text[value_match.end() :]
    return text[: table_match.end()] + updated_table + text[table_end:]


def synchronize_pyproject(path: Path, floor: str) -> bool:
    content = path.read_text()
    updated = replace_toml_scalar(content, "tool.poetry.dependencies", "python", f"^{floor}")
    updated = replace_toml_scalar(updated, "tool.pyright", "pythonVersion", floor)
    updated = replace_toml_scalar(updated, "tool.ty.environment", "python-version", floor)
    return write_if_changed(path, updated)


def quote_versions(versions: Iterable[str], quote: str = '"') -> str:
    return ", ".join(f"{quote}{version}{quote}" for version in versions)


def usable_versions(versions: Iterable[str], floor: str) -> list[str]:
    floor_key = parse_version(floor)
    valid = sorted(
        {version for version in versions if parse_version(version) >= floor_key},
        key=parse_version,
    )
    return valid or [floor]


def synchronize_yaml_version_list(text: str, key: str, floor: str) -> str:
    lines = text.splitlines(keepends=True)
    field_index = next(
        (index for index, line in enumerate(lines) if line.rstrip("\r\n") == f"{key}:"),
        None,
    )
    if field_index is None:
        return text

    field_end = len(lines)
    for index in range(field_index + 1, len(lines)):
        line = lines[index].rstrip("\r\n")
        if line and not line.startswith((" ", "\t", "#", "-")):
            field_end = index
            break

    item_pattern = re.compile(
        r"^(?P<prefix>\s*-\s*)(?P<quote>['\"]?)(?P<version>\d+\.\d+)(?P=quote)"
        r"(?P<suffix>\s*(?:#.*?)?)(?P<newline>\r?\n?)$"
    )
    item_indexes: list[int] = []
    versions: list[str] = []
    for index in range(field_index + 1, field_end):
        match = item_pattern.match(lines[index])
        if match is not None:
            item_indexes.append(index)
            versions.append(match.group("version"))

    if not item_indexes:
        raise ValueError(f"Could not find versions in YAML field {key!r}")

    desired = usable_versions(versions, floor)
    desired_set = set(desired)
    retained: list[int] = []
    replacement_index: int | None = None
    for index, version in zip(item_indexes, versions, strict=True):
        if version in desired_set:
            retained.append(index)
        elif replacement_index is None and floor not in desired_set.intersection(versions):
            replacement_index = index

    if replacement_index is not None:
        retained.append(replacement_index)
        retained.sort()

    replacement_lines: list[str] = []
    retained_iter = iter(sorted(retained))
    retained_index = next(retained_iter, None)
    for index in range(field_index + 1, field_end):
        if index != retained_index:
            if index in item_indexes:
                continue
            replacement_lines.append(lines[index])
            continue

        match = item_pattern.match(lines[index])
        if match is None:
            raise ValueError(f"Could not parse Python version list item: {lines[index]!r}")
        version = match.group("version")
        if version not in desired_set:
            version = floor
        replacement_lines.append(
            f"{match.group('prefix')}{match.group('quote')}{version}{match.group('quote')}"
            f"{match.group('suffix')}{match.group('newline')}"
        )
        retained_index = next(retained_iter, None)

    lines[field_index + 1 : field_end] = replacement_lines
    return "".join(lines)


def synchronize_yaml_scalar(text: str, key: str, floor: str) -> str:
    pattern = re.compile(
        rf"^(?P<prefix>{re.escape(key)}\s*:\s*)"
        r"(?P<quote>['\"]?)(?P<version>\d+\.\d+)(?P=quote)"
        r"(?P<suffix>\s*(?:#.*?)?)(?P<newline>\r?\n?)$",
        re.MULTILINE,
    )
    match = pattern.search(text)
    if match is None:
        raise ValueError(f"Could not find YAML field {key!r}")
    replacement = (
        f"{match.group('prefix')}{match.group('quote')}{floor}{match.group('quote')}"
        f"{match.group('suffix')}{match.group('newline')}"
    )
    return text[: match.start()] + replacement + text[match.end() :]


def synchronize_yaml_scalar_in_field(text: str, field_name: str, key: str, floor: str) -> str:
    lines = text.splitlines(keepends=True)
    field_index = next(
        (index for index, line in enumerate(lines) if line.rstrip("\r\n") == f"{field_name}:"),
        None,
    )
    if field_index is None:
        raise ValueError(f"Could not find YAML field {field_name!r}")

    field_end = len(lines)
    for index in range(field_index + 1, len(lines)):
        line = lines[index].rstrip("\r\n")
        if line and not line.startswith((" ", "\t", "#")):
            field_end = index
            break

    pattern = re.compile(
        rf"^(?P<prefix>\s*{re.escape(key)}\s*:\s*)"
        r"(?P<quote>['\"]?)(?P<version>\d+\.\d+)(?P=quote)"
        r"(?P<suffix>\s*(?:#.*?)?)(?P<newline>\r?\n?)$"
    )
    for index in range(field_index + 1, field_end):
        match = pattern.match(lines[index])
        if match is None:
            continue
        lines[index] = (
            f"{match.group('prefix')}{match.group('quote')}{floor}{match.group('quote')}"
            f"{match.group('suffix')}{match.group('newline')}"
        )
        return "".join(lines)
    raise ValueError(f"Could not find {key!r} in YAML field {field_name!r}")


def synchronize_answers(path: Path, floor: str) -> bool:
    content = path.read_text()
    updated = synchronize_yaml_scalar(content, "python_version", floor)
    updated = synchronize_yaml_version_list(updated, "github_runner_python_version", floor)
    return write_if_changed(path, updated)


def synchronize_workflow_matrix(path: Path, floor: str) -> bool:
    content = path.read_text()
    pattern = re.compile(
        r"^(?P<prefix>\s*python-version:\s*)\[(?P<versions>[^\]]+)\]"
        r"(?P<suffix>\s*(?:#.*?)?)(?P<newline>\r?\n?)$",
        re.MULTILINE,
    )
    match = pattern.search(content)
    if match is None:
        raise ValueError(f"Could not find Python version matrix in {path}")

    versions = re.findall(r"['\"](\d+\.\d+)['\"]", match.group("versions"))
    if not versions or quote_versions(versions).replace('"', "").replace(" ", "") != re.sub(
        r"['\"]|\s", "", match.group("versions")
    ):
        raise ValueError(f"Could not parse Python version matrix in {path}")

    quote = "'" if "'" in match.group("versions") else '"'
    replacement = (
        f"{match.group('prefix')}[{quote_versions(usable_versions(versions, floor), quote)}]"
        f"{match.group('suffix')}{match.group('newline')}"
    )
    return write_if_changed(path, content[: match.start()] + replacement + content[match.end() :])


def synchronize_workflow_scalar(path: Path, floor: str) -> bool:
    content = path.read_text()
    pattern = re.compile(
        r"^(?P<prefix>\s*python-version:\s*)"
        r"(?P<quote>['\"])(?P<version>\d+\.\d+)(?P=quote)"
        r"(?P<suffix>\s*(?:#.*?)?)(?P<newline>\r?\n?)$",
        re.MULTILINE,
    )
    updated = pattern.sub(
        lambda match: (
            f"{match.group('prefix')}{match.group('quote')}{floor}{match.group('quote')}"
            f"{match.group('suffix')}{match.group('newline')}"
        ),
        content,
    )
    return write_if_changed(path, updated)


def synchronize_devcontainer(path: Path, floor: str) -> bool:
    content = path.read_text()
    pattern = re.compile(r'("VARIANT"\s*:\s*["\'])\d+\.\d+(-)')
    match = pattern.search(content)
    if match is None:
        raise ValueError(f"Could not find Python devcontainer VARIANT in {path}")
    replacement = f"{match.group(1)}{floor}{match.group(2)}"
    return write_if_changed(path, content[: match.start()] + replacement + content[match.end() :])


def synchronize_generated(root: Path) -> list[Path]:
    floor = python_floor(root)
    changed: list[Path] = []

    pyproject_path = root / "pyproject.toml"
    if synchronize_pyproject(pyproject_path, floor):
        changed.append(pyproject_path)

    answers_path = root / ".copier-answers.yml"
    if answers_path.exists() and synchronize_answers(answers_path, floor):
        changed.append(answers_path)

    build_workflow = root / ".github/workflows/build.yaml"
    if build_workflow.exists():
        matrix_changed = synchronize_workflow_matrix(build_workflow, floor)
        scalar_changed = synchronize_workflow_scalar(build_workflow, floor)
        if matrix_changed or scalar_changed:
            changed.append(build_workflow)

    for relative_path in (
        ".github/workflows/copier.yaml",
        ".github/workflows/release.yaml",
    ):
        workflow_path = root / relative_path
        if workflow_path.exists() and synchronize_workflow_scalar(workflow_path, floor):
            changed.append(workflow_path)

    devcontainer_path = root / ".devcontainer/devcontainer.json"
    if devcontainer_path.exists() and synchronize_devcontainer(devcontainer_path, floor):
        changed.append(devcontainer_path)

    return changed


def replace_choice_versions(text: str, field_name: str, versions: list[str]) -> str:
    lines = text.splitlines(keepends=True)
    field_index = next(
        (index for index, line in enumerate(lines) if line.rstrip("\r\n") == f"{field_name}:"),
        None,
    )
    if field_index is None:
        return text

    field_end = len(lines)
    for index in range(field_index + 1, len(lines)):
        line = lines[index].rstrip("\r\n")
        if line and not line.startswith((" ", "\t", "#")):
            field_end = index
            break

    choices_index = next(
        (index for index in range(field_index + 1, field_end) if lines[index].lstrip().startswith("choices:")),
        None,
    )
    if choices_index is None or "*python_versions" in lines[choices_index]:
        return text

    list_indexes = [
        index
        for index in range(choices_index + 1, field_end)
        if re.match(r"^\s+-\s+['\"]\d+\.\d+['\"]\s*(?:#.*?)?(?:\r?\n)?$", lines[index])
    ]
    if not list_indexes:
        raise ValueError(f"Could not find Python choices in Copier field {field_name!r}")

    line_versions = []
    for index in list_indexes:
        match = re.search(r"['\"](\d+\.\d+)['\"]", lines[index])
        if match is None:
            raise ValueError(f"Could not parse Python choices in Copier field {field_name!r}")
        line_versions.append(match.group(1))
    if line_versions == versions:
        return text

    desired = set(versions)
    replacement = [
        line
        for line, version in zip([lines[index] for index in list_indexes], line_versions, strict=True)
        if version in desired
    ]
    lines[list_indexes[0] : list_indexes[-1] + 1] = replacement
    return "".join(lines)


def copier_choices(text: str) -> list[str]:
    lines = text.splitlines()
    field_index = lines.index("python_version:")
    field_end = next(
        (
            index
            for index in range(field_index + 1, len(lines))
            if lines[index] and not lines[index].startswith((" ", "\t", "#"))
        ),
        len(lines),
    )
    versions: list[str] = []
    for line in lines[field_index + 1 : field_end]:
        match = re.fullmatch(r"\s+-\s+['\"](\d+\.\d+)['\"](?:\s+#.*?)?", line)
        if match is not None:
            versions.append(match.group(1))
    if not versions:
        raise ValueError("Could not find python_version Copier choices")
    return versions


def synchronize_copier(path: Path, floor: str) -> bool:
    content = path.read_text()
    choices = copier_choices(content)
    if floor not in choices:
        raise ValueError(f"Python floor {floor} is not present in Copier choices: {choices}")
    versions = usable_versions(choices, floor)
    versions = [version for version in versions if version in choices]
    updated = replace_choice_versions(content, "python_version", versions)
    updated = synchronize_yaml_scalar_in_field(updated, "python_version", "default", floor)
    updated = replace_choice_versions(updated, "github_runner_python_version", versions)
    return write_if_changed(path, updated)


def synchronize_readme(path: Path, floor: str) -> bool:
    content = path.read_text()
    updated = re.sub(
        r"(`Python )\d+\.\d+(` and \[higher\])",
        rf"\g<1>{floor}\2",
        content,
        count=1,
    )
    updated = re.sub(
        r"(\| `python_version`\s+\|\s+`)\d+\.\d+(`)",
        rf"\g<1>{floor}\2",
        updated,
        count=1,
    )
    updated = re.sub(
        r"(\| `github_runner_python_version`\s+\|\s+`)\[[^]]+\](`)",
        rf"\g<1>[{floor}]\2",
        updated,
        count=1,
    )
    return write_if_changed(path, updated)


def synchronize_template(root: Path) -> list[Path]:
    floor = python_floor(root)
    changed: list[Path] = []

    copier_path = root / "copier.yml"
    if copier_path.exists() and synchronize_copier(copier_path, floor):
        changed.append(copier_path)

    for relative_path in (
        ".github/assets/.copier-answers-uv.yml",
        ".github/assets/.copier-answers-poetry.yml",
    ):
        answers_path = root / relative_path
        if answers_path.exists() and synchronize_answers(answers_path, floor):
            changed.append(answers_path)

    readme_path = root / "README.md"
    if readme_path.exists() and synchronize_readme(readme_path, floor):
        changed.append(readme_path)

    for workflow_path in sorted((root / ".github/workflows").glob("*.yaml")):
        if synchronize_workflow_scalar(workflow_path, floor):
            changed.append(workflow_path)

    return changed


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("generated", "template"), required=True)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()

    try:
        synchronize = synchronize_generated if args.mode == "generated" else synchronize_template
        changed = synchronize(args.root)
    except (OSError, ValueError) as error:
        parser.error(str(error))

    if changed:
        print("Updated:")
        for path in changed:
            print(f"  {path.relative_to(args.root)}")
    else:
        print("Python settings are already synchronized with SPEC 0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
