import pytest

from fgo_assistant.script_dsl import ScriptValidationError, parse_script

SCRIPT = """
@name 三面周回
@runs 3
@max_steps 50

wait battle_command timeout=20
wave 1
skill 1.a target=3
attack np=1 cards=buster preferred=B,A
if story_skip goto skip else=done
label skip
tap story_skip
label done
finish result=result_next repeat=repeat_quest
"""


def test_parses_fga_style_positions_and_control_flow() -> None:
    script = parse_script(SCRIPT)
    assert script.name == "三面周回"
    assert script.default_runs == 3
    skill = next(item for item in script.instructions if item.opcode == "skill")
    assert skill.arguments == {"owner": 1, "slot": 1, "target": 3, "wait": 0.35}
    assert {"skip", "done"} <= set(script.labels)


@pytest.mark.parametrize(
    "source, message",
    [
        ("point 1.2 0.5", "X 必须在"),
        ("skill 4.1", "从者位置"),
        ("attack np=1,1", "同一宝具不能重复"),
        ("goto missing", "未定义标签"),
        ("sleep -1", "必须在 0..300"),
    ],
)
def test_rejects_unsafe_or_invalid_commands(source: str, message: str) -> None:
    with pytest.raises(ScriptValidationError) as captured:
        parse_script(source)
    assert message in str(captured.value)


def test_script_never_accepts_python_or_shell_commands() -> None:
    with pytest.raises(ScriptValidationError, match="未知命令"):
        parse_script("python -c import_os")


def test_raw_coordinates_require_explicit_opt_in() -> None:
    with pytest.raises(ScriptValidationError, match="allow_coordinates"):
        parse_script("point 0.5 0.5")
    script = parse_script("@allow_coordinates true\npoint 0.5 0.5")
    assert script.allow_coordinates


@pytest.mark.parametrize(
    "source",
    [
        "tap auto_formation",
        "tap 自动编成",
        '@allow_coordinates true\npoint 0.5 0.5 label="一键编成"',
    ],
)
def test_never_allows_auto_formation(source: str) -> None:
    with pytest.raises(ScriptValidationError, match="永远不使用 FGO 的‘自动编成’"):
        parse_script(source)


def test_parses_bounded_adaptive_mechanics_command() -> None:
    instruction = parse_script("adapt mode=skills max_actions=2").instructions[0]
    assert instruction.opcode == "adapt"
    assert instruction.arguments == {"mode": "skills", "max_actions": 2}
