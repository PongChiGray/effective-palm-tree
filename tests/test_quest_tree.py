from fgo_assistant.quest_tree import quest_tree


def test_quest_tree_contains_the_major_fgo_content_categories() -> None:
    labels = {node.label for node in quest_tree().walk()}
    assert {"主线物语", "周回与常驻", "活动与限时内容", "从者相关"} <= labels
    assert "奏章 / Ordeal Call" in labels
    assert "冠位戴冠战" in labels
