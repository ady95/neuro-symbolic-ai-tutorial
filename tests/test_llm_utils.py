from nsai.llm import parse_json


def test_parse_json_plain():
    assert parse_json('{"수량": 1000}') == {"수량": 1000}


def test_parse_json_fenced():
    assert parse_json('```json\n{"수량": 1000}\n```') == {"수량": 1000}
