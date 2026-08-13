from fgo_assistant.quest_tree import quest_tree


def test_repeatable_navigation_keeps_daily_farming_nodes() -> None:
    nodes = {node.id: node for node in quest_tree().walk()}
    assert {"free", "daily", "whitepaper"} <= nodes.keys()
    assert nodes["free"].mooncell_query
    assert nodes["daily"].mooncell_query
    assert nodes["whitepaper"].mooncell_query
