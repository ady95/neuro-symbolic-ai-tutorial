"""34장: 장면 그래프, 사전조건·기대 효과 검사, 계획과 미리 실행, 잡음 있는 실행."""
import random

from nsai.scene import (SCN, Noise, check, execute, observe, plan, relations, scenario, scene_graph,
                        support_of, validate)


def test_scene_graph_relations():
    rs = relations(scene_graph(scenario("S0")))
    assert "cup on table" in rs and "cup reachable" in rs and "cup fitsOn shelf_low" in rs
    assert "shelf_high reachable" not in rs                     # 1.2 m > 팔 높이 1.0 m


def test_preconditions_from_ontology():
    g = scene_graph(scenario("S2"))
    assert check(g, "pick", "pre", "cup") == ["위에 아무것도 없음"]
    assert check(g, "pick", "pre", "lid") == []
    assert "집을 수 있는 물체" in check(scene_graph(scenario("S0")), "pick", "pre", "table")


def test_plans():
    assert plan(scenario("S0"))[0] == [("pick", "cup"), ("place", "cup", "shelf_low")]
    assert plan(scenario("S2"))[0][:2] == [("pick", "lid"), ("place", "lid", "table")]
    steps, why = plan(scenario("S1"))
    assert steps == [] and "놓을 자리가 있음" in why and "놓을 곳에 팔이 닿음" in why
    steps, why = plan(scenario("S3"))
    assert steps == [] and "물체에 팔이 닿음" in why


def test_validate_catches_bad_plans():
    assert validate(scenario("S2"), [("pick", "cup"), ("place", "cup", "shelf_low")])[0] is False
    ok, why = validate(scenario("S0"), [("pick", "cup"), ("place", "cup", "shelf_high")])
    assert not ok and "2단계" in why
    assert validate(scenario("S0"), [("pick", "cup")])[0] is False                 # 목표 미달성
    assert validate(scenario("S0"), [("jump", "cup")])[0] is False


def test_effects_checked_on_observation():
    w = scenario("S0")
    nz = Noise(p_slip=0, p_drop=0, p_bump=0, p_miss=0)
    rnd = random.Random(0)
    assert execute(w, ("pick", "cup"), rnd, nz) == "집음"
    assert check(scene_graph(observe(w, rnd, nz)), "pick", "effect", "cup") == []
    assert execute(w, ("place", "cup", "shelf_low"), rnd, nz) == "놓음"
    assert check(scene_graph(observe(w, rnd, nz)), "place", "effect", "cup", "shelf_low") == []


def test_bump_detected_by_scene_not_by_gripper():
    w = scenario("S0")
    rnd = random.Random(0)
    execute(w, ("pick", "cup"), rnd, Noise(p_slip=0))
    execute(w, ("place", "cup", "shelf_low"), rnd, Noise(p_drop=0, p_bump=1.0))
    assert w.holding is None                                    # 그리퍼 센서로는 성공처럼 보인다
    assert support_of(w, w.objs["cup"]).name == "floor"
    failed = check(scene_graph(observe(w, rnd, Noise(p_miss=0))), "place", "effect", "cup", "shelf_low")
    assert failed == ["목표 위에 놓임"]


def test_missed_object_causes_false_alarm():
    w = scenario("S0")
    w.missed.add("cup")
    assert (SCN.cup, SCN.on, SCN.table) not in scene_graph(w)
