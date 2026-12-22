"""Tests for Skills.registry and built-in Skills.calculator."""

import asyncio

import Skills.calculator  # noqa: F401
from Skills.registry import Skill, SkillParam, SkillRegistry, registry


def test_calculator_registered_and_solves():
    names = registry.list_names()
    assert "calculator" in names
    assert "unit_convert" in names

    res = asyncio.run(registry.call("calculator", {"expression": "x**2 - 5*x + 6", "mode": "solve"}))
    assert res.success is True
    assert "2" in str(res.output) and "3" in str(res.output)

    conv = asyncio.run(
        registry.call("unit_convert", {"value": 100.0, "from_unit": "km", "to_unit": "m"})
    )
    assert conv.success is True
    assert "100000" in str(conv.output)


def test_custom_skill_registration_and_missing_arg_guard():
    local_reg = SkillRegistry()

    async def echo_handler(msg: str) -> str:
        return f"echo:{msg}"

    local_reg.register(
        Skill(
            name="echo",
            description="Echo input.",
            params=[SkillParam(name="msg", type="string", description="Message.", required=True)],
            handler=echo_handler,
        )
    )

    ok = asyncio.run(local_reg.call("echo", {"msg": "hi"}))
    assert ok.success is True
    assert ok.output == "echo:hi"

    err = asyncio.run(local_reg.call("echo", {}))
    assert err.success is False
    assert "Missing required params" in (err.error or "")
