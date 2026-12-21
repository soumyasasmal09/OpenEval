"""Static discovery of common Python agent tool declarations."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence


_UNKNOWN = object()
_TYPE_NAMES = {
    "str": "string",
    "string": "string",
    "int": "integer",
    "integer": "integer",
    "float": "number",
    "double": "number",
    "number": "number",
    "bool": "boolean",
    "boolean": "boolean",
    "dict": "object",
    "object": "object",
}
_DECORATOR_NAMES = {"tool", "function_tool", "tool_function"}
_TOOL_CLASS_BASES = {"BaseTool", "MockTool", "StructuredTool"}
_IGNORED_DIRECTORIES = {
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".tox",
    ".venv",
    "__pycache__",
    "build",
    "dist",
    "node_modules",
    "site-packages",
    "tests",
    "venv",
}


@dataclass(frozen=True)
class ToolDiscoveryResult:
    entry_point: str
    source_files: list[Path]
    tools: list[dict[str, Any]]


def _dotted_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _dotted_name(node.value)
        return f"{prefix}.{node.attr}" if prefix else node.attr
    return ""


def _literal(node: ast.AST, constants: dict[str, Any]) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return constants.get(node.id, _UNKNOWN)
    if isinstance(node, ast.Attribute):
        enum_name = node.attr.lower()
        if enum_name in {
            "array",
            "boolean",
            "integer",
            "null",
            "number",
            "object",
            "string",
        }:
            return enum_name
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        values = [_literal(item, constants) for item in node.elts]
        if any(value is _UNKNOWN for value in values):
            return _UNKNOWN
        if isinstance(node, ast.Tuple):
            return tuple(values)
        if isinstance(node, ast.Set):
            return set(values)
        return values
    if isinstance(node, ast.Dict):
        pairs = [
            (_literal(key, constants), _literal(value, constants))
            for key, value in zip(node.keys, node.values)
        ]
        if any(key is _UNKNOWN or value is _UNKNOWN for key, value in pairs):
            return _UNKNOWN
        return dict(pairs)
    if isinstance(node, ast.Call) and _dotted_name(node.func) in {
        "list",
        "tuple",
    } and len(node.args) == 1:
        value = _literal(node.args[0], constants)
        if isinstance(value, (list, tuple, set)):
            return list(value) if _dotted_name(node.func) == "list" else tuple(value)
    return _UNKNOWN


def _module_constants(tree: ast.Module) -> dict[str, Any]:
    constants: dict[str, Any] = {}
    assignments = [
        node
        for node in tree.body
        if isinstance(node, (ast.Assign, ast.AnnAssign))
    ]
    for _ in range(len(assignments) + 1):
        changed = False
        for node in assignments:
            value_node = node.value
            if value_node is None:
                continue
            value = _literal(value_node, constants)
            if value is _UNKNOWN:
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and constants.get(target.id, _UNKNOWN) != value:
                    constants[target.id] = value
                    changed = True
        if not changed:
            break
    return constants


def _annotation_schema(node: ast.AST | None) -> dict[str, Any]:
    if node is None:
        return {}
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        name = node.value.rsplit(".", 1)[-1]
        return {"type": _TYPE_NAMES[name]} if name in _TYPE_NAMES else {}

    name = _dotted_name(node).rsplit(".", 1)[-1]
    if name in _TYPE_NAMES:
        return {"type": _TYPE_NAMES[name]}
    if isinstance(node, ast.Subscript):
        container = _dotted_name(node.value).rsplit(".", 1)[-1]
        if container in {"list", "List", "Sequence", "tuple"}:
            return {
                "type": "array",
                "items": _annotation_schema(node.slice),
            }
        if container in {"dict", "Dict", "Mapping"}:
            return {"type": "object", "additionalProperties": True}
        if container in {"Optional", "Union"}:
            parts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            schemas = [_annotation_schema(part) for part in parts]
            schemas = [schema for schema in schemas if schema]
            if schemas:
                if any(
                    isinstance(part, ast.Constant) and part.value is None
                    for part in parts
                ):
                    return {"anyOf": [*schemas, {"type": "null"}]}
                return {"anyOf": schemas}
    return {}


def _function_tool(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    name: str | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    positional = function.args.args
    defaults = [None] * (len(positional) - len(function.args.defaults))
    defaults.extend(function.args.defaults)
    properties: dict[str, Any] = {}
    required: list[str] = []
    for argument, default in zip(positional, defaults):
        if argument.arg in {"self", "cls"}:
            continue
        properties[argument.arg] = _annotation_schema(argument.annotation)
        if default is None:
            required.append(argument.arg)
    for argument, default in zip(function.args.kwonlyargs, function.args.kw_defaults):
        properties[argument.arg] = _annotation_schema(argument.annotation)
        if default is None:
            required.append(argument.arg)

    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return {
        "name": name or function.name,
        "description": description or ast.get_docstring(function) or "",
        "parameters": schema,
        "is_write": False,
        "requires_approval": False,
    }


def _decorator_tool(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
) -> dict[str, Any] | None:
    for decorator in function.decorator_list:
        decorator_name = decorator.func if isinstance(decorator, ast.Call) else decorator
        short_name = _dotted_name(decorator_name).rsplit(".", 1)[-1].lower()
        if short_name not in _DECORATOR_NAMES:
            continue
        name = None
        description = None
        if isinstance(decorator, ast.Call):
            if decorator.args and isinstance(decorator.args[0], ast.Constant):
                if isinstance(decorator.args[0].value, str):
                    name = decorator.args[0].value
            for keyword in decorator.keywords:
                if keyword.arg in {"name", "description"} and isinstance(
                    keyword.value, ast.Constant
                ):
                    if keyword.arg == "name":
                        name = str(keyword.value.value)
                    else:
                        description = str(keyword.value.value)
        return _function_tool(function, name=name, description=description)
    return None


def _schema_from_value(value: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(value, (list, tuple)):
        for item in value:
            found.extend(_schema_from_value(item))
        return found
    if not isinstance(value, dict):
        return found

    declarations = value.get("function_declarations")
    if isinstance(declarations, (list, tuple)):
        for declaration in declarations:
            found.extend(_schema_from_value(declaration))
        return found

    function = value.get("function")
    if isinstance(function, dict):
        if isinstance(function.get("name"), str):
            found.append(
                {
                    "name": function["name"],
                    "description": function.get("description", ""),
                    "parameters": _normalize_schema_types(
                        function.get(
                            "parameters", {"type": "object", "properties": {}}
                        )
                    ),
                    "is_write": value.get("is_write", False),
                    "requires_approval": value.get("requires_approval", False),
                }
            )
        return found

    name = value.get("name")
    parameters = value.get("parameters", value.get("input_schema"))
    if isinstance(name, str) and isinstance(parameters, dict):
        found.append(
            {
                "name": name,
                "description": value.get("description", ""),
                "parameters": _normalize_schema_types(parameters),
                "is_write": value.get(
                    "is_write", value.get("x-open-eval-is-write", False)
                ),
                "requires_approval": value.get(
                    "requires_approval",
                    value.get("x-open-eval-requires-approval", False),
                ),
            }
        )
    return found


def _normalize_schema_types(value: Any) -> Any:
    if isinstance(value, dict):
        normalized = {}
        for key, child in value.items():
            if key == "type" and isinstance(child, str):
                normalized[key] = child.lower()
            elif key == "type" and isinstance(child, list):
                normalized[key] = [
                    item.lower() if isinstance(item, str) else item
                    for item in child
                ]
            else:
                normalized[key] = _normalize_schema_types(child)
        return normalized
    if isinstance(value, list):
        return [_normalize_schema_types(item) for item in value]
    return value


def _tool_class(
    node: ast.ClassDef,
    constants: dict[str, Any],
    classes: dict[str, ast.ClassDef],
) -> dict[str, Any] | None:
    bases = {_dotted_name(base).rsplit(".", 1)[-1] for base in node.bases}
    if not bases.intersection(_TOOL_CLASS_BASES):
        return None

    fields: dict[str, Any] = {}
    args_schema_name = None
    for statement in node.body:
        if isinstance(statement, ast.Assign):
            value = _literal(statement.value, constants)
            for target in statement.targets:
                if isinstance(target, ast.Name):
                    if value is not _UNKNOWN:
                        fields[target.id] = value
                    elif target.id == "args_schema" and isinstance(
                        statement.value, ast.Name
                    ):
                        args_schema_name = statement.value.id
        elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
            value = (
                _literal(statement.value, constants)
                if statement.value is not None
                else _UNKNOWN
            )
            if value is not _UNKNOWN:
                fields[statement.target.id] = value
            elif statement.target.id == "args_schema" and isinstance(
                statement.value, ast.Name
            ):
                args_schema_name = statement.value.id

    parameters = fields.get("parameters")
    if not isinstance(parameters, dict) and args_schema_name is not None:
        schema_class = classes.get(args_schema_name)
        if schema_class is not None:
            properties: dict[str, Any] = {}
            required: list[str] = []
            for statement in schema_class.body:
                if not isinstance(statement, ast.AnnAssign) or not isinstance(
                    statement.target, ast.Name
                ):
                    continue
                field_name = statement.target.id
                properties[field_name] = _annotation_schema(statement.annotation)
                if _is_required_schema_field(statement.value):
                    required.append(field_name)
            parameters = {"type": "object", "properties": properties}
            if required:
                parameters["required"] = required

    if not isinstance(fields.get("name"), str):
        return None
    if not isinstance(parameters, dict):
        parameters = {"type": "object", "properties": {}}
    return {
        "name": fields["name"],
        "description": fields.get("description", ""),
        "parameters": _normalize_schema_types(parameters),
        "is_write": fields.get("is_write", False),
        "requires_approval": fields.get("requires_approval", False),
    }


def _is_required_schema_field(value: ast.AST | None) -> bool:
    if value is None or (
        isinstance(value, ast.Constant) and value.value is Ellipsis
    ):
        return True
    if not isinstance(value, ast.Call):
        return False
    if _dotted_name(value.func).rsplit(".", 1)[-1] != "Field":
        return False
    for keyword in value.keywords:
        if keyword.arg == "default":
            return (
                isinstance(keyword.value, ast.Constant)
                and keyword.value.value is Ellipsis
            )
        if keyword.arg == "default_factory":
            return False
    if value.args:
        return isinstance(value.args[0], ast.Constant) and value.args[0].value is Ellipsis
    return True


def _function_refs(
    node: ast.AST,
    functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef],
) -> list[dict[str, Any]]:
    refs: list[dict[str, Any]] = []
    for child in ast.walk(node):
        if isinstance(child, ast.Name) and child.id in functions:
            function = functions[child.id]
            refs.append(_decorator_tool(function) or _function_tool(function))
    return refs


def _module_tools(tree: ast.Module) -> list[dict[str, Any]]:
    constants = _module_constants(tree)
    functions = {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    classes = {
        node.name: node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)
    }
    discovered: list[dict[str, Any]] = []

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            tool = _decorator_tool(node)
            if tool is not None:
                discovered.append(tool)
        elif isinstance(node, ast.ClassDef):
            tool = _tool_class(node, constants, classes)
            if tool is not None:
                discovered.append(tool)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [
                target.id.upper()
                for target in targets
                if isinstance(target, ast.Name)
            ]
            if any("TOOL" in name or "FUNCTION" in name for name in names):
                value = _literal(node.value, constants) if node.value is not None else _UNKNOWN
                if value is not _UNKNOWN:
                    discovered.extend(_schema_from_value(value))

        if not isinstance(node, ast.Call):
            continue

        call_path = _dotted_name(node.func)
        call_name = call_path.rsplit(".", 1)[-1]
        for keyword in node.keywords:
            if keyword.arg not in {"tools", "functions", "function_declarations"}:
                continue
            value = _literal(keyword.value, constants)
            if value is not _UNKNOWN:
                discovered.extend(_schema_from_value(value))
            discovered.extend(_function_refs(keyword.value, functions))

        if call_name in {"FunctionDeclaration", "FunctionDeclarationConfig"}:
            arguments = {
                keyword.arg: _literal(keyword.value, constants)
                for keyword in node.keywords
                if keyword.arg
            }
            parameters = arguments.get("parameters")
            if (
                isinstance(arguments.get("name"), str)
                and isinstance(parameters, dict)
            ):
                discovered.append(
                    {
                        "name": arguments["name"],
                        "description": arguments.get("description", ""),
                        "parameters": _normalize_schema_types(parameters),
                    }
                )
        if call_name in {"FunctionTool", "StructuredTool"} or (
            call_name == "from_function" and "StructuredTool" in call_path
        ):
            for keyword in node.keywords:
                if keyword.arg in {"func", "function"}:
                    discovered.extend(_function_refs(keyword.value, functions))

    unique: dict[str, dict[str, Any]] = {}
    for tool in discovered:
        name = tool.get("name")
        if isinstance(name, str) and name:
            unique.setdefault(name, tool)
    return [unique[name] for name in sorted(unique)]


def _module_path(root: Path, module_name: str) -> Path:
    parts = module_name.split(".")
    module_file = root.joinpath(*parts).with_suffix(".py")
    package_file = root.joinpath(*parts, "__init__.py")
    if module_file.is_file():
        return module_file
    if package_file.is_file():
        return package_file
    raise FileNotFoundError(
        f"Static tool discovery could not find module '{module_name}' under {root}."
    )


def validate_python_entry_point(project_root: Path, entry_point: str) -> Path:
    module_name, separator, attribute = entry_point.partition(":")
    if not separator or not module_name or not attribute:
        raise ValueError(
            f"Entry point '{entry_point}' must use 'module:attribute' syntax."
        )
    module_file = _module_path(project_root.expanduser().resolve(), module_name)
    try:
        tree = ast.parse(
            module_file.read_text(encoding="utf-8"),
            filename=str(module_file),
        )
    except (OSError, UnicodeDecodeError, SyntaxError) as exc:
        raise ValueError(f"Could not inspect entry point {module_file}: {exc}") from exc

    top_level_names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            top_level_names.add(node.name)
        elif isinstance(node, ast.Import):
            top_level_names.update(
                alias.asname or alias.name.split(".", 1)[0] for alias in node.names
            )
        elif isinstance(node, ast.ImportFrom):
            top_level_names.update(alias.asname or alias.name for alias in node.names)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            top_level_names.update(
                target.id for target in targets if isinstance(target, ast.Name)
            )
    if attribute.split(".", 1)[0] not in top_level_names:
        raise ValueError(
            f"Entry point '{entry_point}' was not found in {module_file}."
        )
    return module_file


def _python_files(directory: Path) -> list[Path]:
    return sorted(
        path
        for path in directory.rglob("*.py")
        if not any(part in _IGNORED_DIRECTORIES for part in path.parts)
    )


def discover_python_tools(
    project_root: Path,
    entry_point: str,
    scan_paths: Sequence[Path] = (),
) -> ToolDiscoveryResult:
    """Read tool declarations from source without importing or executing it."""
    root = project_root.expanduser().resolve()
    entry_file = validate_python_entry_point(root, entry_point)
    module_name = entry_point.partition(":")[0]
    module_parts = module_name.split(".")
    package_root = root / module_parts[0]
    if not package_root.is_dir():
        package_root = entry_file.parent

    files = {entry_file}
    files.update(_python_files(package_root))
    for path in scan_paths:
        scan_path = path if path.is_absolute() else root / path
        if scan_path.is_file() and scan_path.suffix == ".py":
            files.add(scan_path.resolve())
        elif scan_path.is_dir():
            files.update(
                source
                for source in scan_path.rglob("*.py")
                if not any(
                    part in (_IGNORED_DIRECTORIES - {"tests"})
                    for part in source.parts
                )
            )
        else:
            raise FileNotFoundError(f"Tool discovery scan path not found: {scan_path}")

    definitions: dict[str, dict[str, Any]] = {}
    for source_file in sorted(files):
        try:
            tree = ast.parse(
                source_file.read_text(encoding="utf-8"),
                filename=str(source_file),
            )
        except (OSError, UnicodeDecodeError, SyntaxError) as exc:
            raise ValueError(f"Could not statically analyze {source_file}: {exc}") from exc
        for tool in _module_tools(tree):
            definitions.setdefault(tool["name"], tool)

    return ToolDiscoveryResult(
        entry_point=entry_point,
        source_files=sorted(files),
        tools=[definitions[name] for name in sorted(definitions)],
    )
