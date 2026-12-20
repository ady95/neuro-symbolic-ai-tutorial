"""탁상 로봇 시뮬레이션과 장면 그래프 (34장).

    World          물체의 위치·크기와 그리퍼 상태 (기하). 물리 엔진 없이 단순화했다.
    scene_graph()  기하 → 관계(on, holds, reachable, fitsOn) — 기호 쪽이 보는 세계
    check()        ontology/scene.ttl에 SPARQL ASK로 선언된 사전조건·기대 효과 검사
    plan()         목표(컵을 선반에)를 위한 행동열. 가리는 물체(뚜껑)는 먼저 치운다
    validate()     행동열을 잡음 없는 복사본에서 미리 실행하며 단계마다 사전조건 검사
    execute()      실제 실행 — 미끄러짐·떨어뜨림이 일어날 수 있다
    observe()      관측 — 위치 잡음과 물체 누락이 있다
"""
from __future__ import annotations

import copy
import math
import random
from dataclasses import dataclass, field
from pathlib import Path

from rdflib import RDF, Graph, Literal, Namespace

SCENE_TTL = Path(__file__).resolve().parent.parent / "ontology" / "scene.ttl"
SCN = Namespace("https://example.org/scene#")
REACH_XY, REACH_Z = 0.8, 1.0          # 팔이 닿는 수평 거리·높이 (m)
ON_TOL = 0.015
_ONTO: Graph | None = None


def ontology() -> Graph:
    global _ONTO
    if _ONTO is None:
        _ONTO = Graph()
        _ONTO.parse(SCENE_TTL, format="turtle")
    return _ONTO


@dataclass
class Obj:
    name: str
    kind: str                         # Cup, Lid, Box, Table, Shelf, Floor
    x: float
    y: float
    z: float                          # 바닥면 높이
    w: float
    d: float
    h: float

    @property
    def top(self) -> float:
        return self.z + self.h

    def contains_xy(self, x: float, y: float) -> bool:
        return abs(x - self.x) <= self.w / 2 and abs(y - self.y) <= self.d / 2


SURFACES = ("Table", "Shelf", "Floor")


@dataclass
class World:
    objs: dict[str, Obj]
    holding: str | None = None
    missed: set[str] = field(default_factory=set)       # 관측에서 놓친 물체

    def surfaces(self):
        return [o for o in self.objs.values() if o.kind in SURFACES]

    def movable(self):
        return [o for o in self.objs.values() if o.kind not in SURFACES]


def base_world() -> World:
    objs = [
        Obj("floor", "Floor", 0.0, 0.0, -0.01, 4.0, 4.0, 0.01),
        Obj("table", "Table", 0.55, 0.0, 0.0, 0.7, 1.0, 0.7),
        Obj("shelf_low", "Shelf", 0.0, 0.65, 0.38, 0.6, 0.3, 0.02),
        Obj("shelf_high", "Shelf", 0.0, 0.65, 1.18, 0.6, 0.3, 0.02),
        Obj("cup", "Cup", 0.5, 0.0, 0.7, 0.08, 0.08, 0.10),
    ]
    return World({o.name: o for o in objs})


def scenario(key: str) -> World:
    """S0 기준 / S1 아래 칸에 상자 / S2 컵에 뚜껑 / S3 컵이 먼 곳에."""
    w = base_world()
    if key == "S1":
        w.objs["box"] = Obj("box", "Box", 0.0, 0.65, 0.40, 0.56, 0.28, 0.25)
    elif key == "S2":
        w.objs["lid"] = Obj("lid", "Lid", 0.5, 0.0, 0.80, 0.09, 0.09, 0.01)
    elif key == "S3":
        w.objs["cup"].x, w.objs["cup"].y = 0.85, 0.35
    return w


# ── 기하 → 관계 ──────────────────────────────────────────
def support_of(w: World, o: Obj) -> Obj | None:
    if o.name == w.holding:
        return None
    best = None
    for s in w.objs.values():
        if s is o or s.name == w.holding or s.name in w.missed:
            continue
        if abs(o.z - s.top) < ON_TOL and s.contains_xy(o.x, o.y):
            best = s if best is None or s.top > best.top else best
    return best


def reachable(o: Obj) -> bool:
    z = o.top if o.kind in SURFACES else o.z + o.h / 2
    return math.hypot(o.x, o.y) <= REACH_XY and z <= REACH_Z


def free_spot(w: World, o: Obj, s: Obj, margin: float = 0.02) -> tuple[float, float] | None:
    """받침면 s 위에 물체 o를 놓을 빈자리. 다른 물체와 겹치지 않고 팔이 닿는 곳 중 중심에 가까운 곳."""
    if s.kind == "Floor":
        return None
    others = [p for p in w.objs.values() if p is not o and p.name != w.holding and support_of(w, p) is s]
    cands = []
    step = 0.02
    nx, ny = int(s.w / step), int(s.d / step)
    for i in range(nx + 1):
        for j in range(ny + 1):
            x = s.x - s.w / 2 + i * step
            y = s.y - s.d / 2 + j * step
            if abs(x - s.x) > (s.w - o.w) / 2 or abs(y - s.y) > (s.d - o.d) / 2:
                continue
            if math.hypot(x, y) > REACH_XY:
                continue
            if any(abs(x - p.x) < (o.w + p.w) / 2 + margin and abs(y - p.y) < (o.d + p.d) / 2 + margin
                   for p in others):
                continue
            cands.append(((x - s.x) ** 2 + (y - s.y) ** 2, round(x, 3), round(y, 3)))
    return min(cands)[1:] if cands else None


def scene_graph(w: World) -> Graph:
    g = Graph()
    for o in w.objs.values():
        if o.name in w.missed:
            continue
        n = SCN[o.name]
        g.add((n, RDF.type, SCN[o.kind]))
        if reachable(o):
            g.add((n, SCN.reachable, Literal(True)))
        s = support_of(w, o)
        if s is not None:
            g.add((n, SCN.on, SCN[s.name]))
    if w.holding:
        g.add((SCN.gripper, SCN.holds, SCN[w.holding]))
    for o in w.movable():
        if o.name in w.missed or o.kind == "Box":
            continue
        for s in w.surfaces():
            if free_spot(w, o, s) is not None:
                g.add((SCN[o.name], SCN.fitsOn, SCN[s.name]))
    return g


def relations(g: Graph) -> list[str]:
    short = lambda u: str(u).split("#")[1]  # noqa: E731
    out = [f"{short(s)} on {short(o)}" for s, o in g.subject_objects(SCN.on)]
    out += [f"gripper holds {short(o)}" for o in g.objects(SCN.gripper, SCN.holds)]
    out += [f"{short(s)} reachable" for s in g.subjects(SCN.reachable, None)]
    out += [f"{short(s)} fitsOn {short(o)}" for s, o in g.subject_objects(SCN.fitsOn)]
    return sorted(out)


# ── 조건 검사 ────────────────────────────────────────────
def check(g: Graph, action: str, part: str, o: str, s: str | None = None) -> list[str]:
    """part="pre"|"effect". 만족하지 못한 조건의 이름 목록 (비면 통과)."""
    onto = ontology()
    data = g + onto
    bind = {"o": SCN[o]}
    if s:
        bind["s"] = SCN[s]
    failed = []
    for c in sorted(onto.objects(SCN[action], SCN[part])):
        q = "PREFIX scn: <https://example.org/scene#>\nPREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\n"
        if not data.query(q + str(onto.value(c, SCN.ask)), initBindings=bind).askAnswer:
            failed.append(str(onto.value(c, SCN_LABEL)))
    return failed


SCN_LABEL = Namespace("http://www.w3.org/2000/01/rdf-schema#").label


# ── 계획과 미리 실행 ─────────────────────────────────────
Step = tuple  # ("pick", 물체) | ("place", 물체, 받침면)


def apply_ideal(w: World, step: Step) -> None:
    if step[0] == "pick":
        w.holding = step[1]
    else:
        o, s = w.objs[step[1]], w.objs[step[2]]
        spot = free_spot(w, o, s)
        o.x, o.y, o.z = spot[0], spot[1], s.top
        w.holding = None


def validate(w: World, steps: list[Step]) -> tuple[bool, str]:
    sim = copy.deepcopy(w)
    for i, st in enumerate(steps):
        if st[0] not in ("pick", "place") or st[1] not in sim.objs or (st[0] == "place" and
                                                                       (len(st) < 3 or st[2] not in sim.objs)):
            return False, f"{i + 1}단계 {st}: 알 수 없는 행동이나 물체"
        failed = check(scene_graph(sim), st[0], "pre", st[1], st[2] if st[0] == "place" else None)
        if failed:
            return False, f"{i + 1}단계 {' '.join(st)}: 사전조건 불만족 — " + ", ".join(f"'{c}'" for c in failed)
        apply_ideal(sim, st)
    g = scene_graph(sim)
    if not any(str(g.value(SCN.cup, SCN.on)).endswith(x) for x in ("shelf_low", "shelf_high")):
        return False, "행동열을 마쳐도 컵이 선반 위에 있지 않음"
    return True, "OK"


def plan(w: World, target_obj: str = "cup") -> tuple[list[Step], str]:
    """컵을 선반에. 컵 위의 물체를 탁자로 치우고, 놓을 수 있는 선반 칸을 고른다. 불가능하면 ([], 사유)."""
    steps: list[Step] = []
    sim = copy.deepcopy(w)
    o = sim.objs[target_obj]
    for b in [b for b in sim.movable() if support_of(sim, b) is o]:
        steps += [("pick", b.name), ("place", b.name, "table")]
        apply_ideal(sim, steps[-2])
        apply_ideal(sim, steps[-1])
    g = scene_graph(sim)
    blocked = check(g, "pick", "pre", target_obj)
    if blocked:
        return [], f"{target_obj} 집기 불가 — 불만족 조건 " + ", ".join(f"'{c}'" for c in blocked)
    sim.holding = target_obj
    reasons = []
    for shelf in ("shelf_low", "shelf_high"):
        failed = check(scene_graph(sim), "place", "pre", target_obj, shelf)
        if not failed:
            steps += [("pick", target_obj), ("place", target_obj, shelf)]
            return steps, "OK"
        reasons.append(f"{shelf}: " + ", ".join(f"'{c}'" for c in failed))
    return [], "놓을 수 있는 선반 칸 없음 — 불만족 조건 " + " / ".join(reasons)


# ── 실제 실행과 관측 ─────────────────────────────────────
@dataclass
class Noise:
    p_slip: float = 0.08              # 집기 실패 (물체는 그대로)
    p_drop: float = 0.03              # 옮기다 떨어뜨림 (바닥으로)
    p_bump: float = 0.04              # 놓다가 밀려 떨어짐 (바닥으로)
    drift: float = 0.01               # 놓는 위치 오차 (m)
    obs_sigma: float = 0.004          # 관측 위치 잡음 (m)
    p_miss: float = 0.02              # 관측에서 물체를 놓침


def execute(w: World, step: Step, rnd: random.Random, nz: Noise) -> str:
    """실제 세계를 바꾼다. 무슨 일이 일어났는지 돌려준다 (평가용 — 로봇은 모른다)."""
    o = w.objs[step[1]]
    if step[0] == "pick":
        if w.holding or not reachable(o) or any(support_of(w, p) is o for p in w.movable()):
            return "집지 못함(물리적 불가)"
        if rnd.random() < nz.p_slip:
            return "미끄러짐"
        w.holding = o.name
        return "집음"
    if w.holding != o.name:
        return "쥔 물체 없음"
    s = w.objs[step[2]]
    spot = free_spot(w, o, s) if reachable(s) else None
    w.holding = None
    if rnd.random() < nz.p_drop or spot is None:
        o.x, o.y, o.z = o.x, o.y, 0.0
        return "떨어뜨림"
    if rnd.random() < nz.p_bump:
        o.x, o.y, o.z = s.x, s.y + s.d / 2 + 0.1, 0.0
        return "밀려 떨어짐"
    o.x, o.y, o.z = spot[0] + rnd.gauss(0, nz.drift), spot[1] + rnd.gauss(0, nz.drift), s.top
    return "놓음"


def observe(w: World, rnd: random.Random, nz: Noise) -> World:
    """카메라로 본 세계 — 위치 잡음, 가끔 물체를 놓친다. 그리퍼 센서(쥐고 있는지)는 정확하다."""
    v = copy.deepcopy(w)
    for o in v.movable():
        if o.name == v.holding:
            continue
        o.x += rnd.gauss(0, nz.obs_sigma)
        o.y += rnd.gauss(0, nz.obs_sigma)
        o.z += rnd.gauss(0, nz.obs_sigma)
        if rnd.random() < nz.p_miss:
            v.missed.add(o.name)
    return v
