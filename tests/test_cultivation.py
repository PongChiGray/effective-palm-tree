from fgo_assistant.cultivation import (
    CultivationGoal,
    CultivationPlanner,
    FarmingSource,
    LevelTarget,
    MaterialAmount,
    MooncellFarmingReader,
)


class StubRequirements:
    def requirements_for(self, goal: CultivationGoal) -> tuple[MaterialAmount, ...]:
        assert goal.servant == "测试从者"
        return (MaterialAmount("英雄之证", 10), MaterialAmount("虚影之尘", 4))


class StubFarming:
    def sources_for(self, material: str) -> tuple[FarmingSource, ...]:
        if material == "英雄之证":
            return (
                FarmingSource(material, "效率较低", 21, 0.2, 105, "https://example.test/proof"),
                FarmingSource(material, "效率较高", 21, 0.4, 52.5, "https://example.test/proof"),
            )
        return (FarmingSource(material, "尘之自由关卡", 21, 0.5, 42, "https://example.test/dust"),)


def test_planner_subtracts_known_stock_and_rounds_up_expected_runs() -> None:
    planner = CultivationPlanner(StubRequirements(), StubFarming())
    goal = CultivationGoal("测试从者", "测试从者", ascension=LevelTarget(0, 4))
    plan = planner.build([goal], {"英雄之证": 3, "虚影之尘": 4}, inventory_confirmed_complete=True)
    proof, dust = plan.tasks
    assert proof.deficit == 7
    assert proof.source is not None and proof.source.stage == "效率较高"
    assert proof.expected_runs == 18
    assert proof.expected_ap == 378
    assert dust.status == "库存充足。"


def test_planner_never_assumes_unscanned_material_is_zero() -> None:
    planner = CultivationPlanner(StubRequirements(), StubFarming())
    goal = CultivationGoal("测试从者", "测试从者")
    plan = planner.build([goal], {}, inventory_confirmed_complete=False)
    assert all(task.owned is None for task in plan.tasks)
    assert "库存未可靠读出" in plan.tasks[0].status


class BrokenRequirements:
    def requirements_for(self, _: CultivationGoal) -> tuple[MaterialAmount, ...]:
        raise ValueError("页面没有 3->4 的素材数据")

    class mooncell:
        @staticmethod
        def page_url(name: str) -> str:
            return f"https://example.test/{name}"


def test_requirement_parse_failure_becomes_a_review_issue() -> None:
    planner = CultivationPlanner(BrokenRequirements(), StubFarming())
    plan = planner.build([CultivationGoal("测试从者", "测试从者")], {}, inventory_confirmed_complete=True)
    assert not plan.requirements
    assert plan.review_issues[0].kind == "requirements"
    assert "待人工确认" in plan.format()


class StubMooncell:
    def rendered_html(self, _: str) -> str:
        return """
        <table>
          <tr><th>关卡效率一览</th></tr>
          <tr><th>消耗</th><th>关卡</th><th>每个所需AP均值</th><th>每场掉落率均值</th></tr>
          <tr><td>21 AP</td><td>旧关卡</td><td>105</td><td>20%</td></tr>
          <tr><td>40 AP</td><td>新关卡</td><td>35.46</td><td>112.8%</td></tr>
        </table>
        """

    def page_url(self, material: str) -> str:
        return f"https://example.test/{material}"


def test_farming_reader_uses_the_rendered_mooncell_efficiency_table() -> None:
    sources = MooncellFarmingReader(StubMooncell()).sources_for("月光核")
    assert [source.stage for source in sources] == ["新关卡", "旧关卡"]
    assert sources[0].expected_yield == 1.128
    assert sources[0].effective_ap == 35.46
