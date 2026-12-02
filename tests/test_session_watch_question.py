import session_watch as sw


def test_dialog_question_text_is_read():
    objs = [{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "AskUserQuestion",
             "input": {"questions": [{"question": "Which project?",
                                      "options": [{"label": "A"}, {"label": "B"}, {"x": 1}]}, "junk"]}}]}}]
    r = sw.recap_from(objs)
    assert r.last_text == "Which project? Options: A; B."
    assert r.recent_tools == ["AskUserQuestion"]


def test_plan_text_is_read_and_odd_input_ignored():
    plan = [{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "ExitPlanMode",
             "input": {"plan": "Do X"}}]}}]
    assert sw.recap_from(plan).last_text == "Plan for approval: Do X"
    odd = [{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "AskUserQuestion", "input": 5}]}}]
    assert sw.recap_from(odd).last_text is None
