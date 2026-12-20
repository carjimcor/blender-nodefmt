# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of the add-on operators: sorting with progress, Esc, undo, Sort Selection, Check,
Collapse Sockets, Expand Sockets, Capture Tree.

    blender --factory-startup --enable-event-simulate --python tests/test_operators.py

Registers the add-on from this folder (not installed), appends a few examples from examples/
and drives the operators as the panel does (INVOKE_DEFAULT: modal, with progress), letting
Blender run between steps. --enable-event-simulate lets the test press Esc (and blocks real
input while it runs). Prints one line per test and exits 1 if any fails.
"""

import itertools
import os
import re
import sys
import traceback

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
EXAMPLES = ("NF010", "NF032", "NF030")
RESULTS = []


def test(name, ok, info=""):
    """Record and print one result."""
    RESULTS.append(bool(ok))
    print(f"{'ok  ' if ok else 'FAIL'} {name}{': ' + info if info else ''}", flush=True)


def append(code):
    """The node group of examples/<code>.blend, appended."""
    with bpy.data.libraries.load(os.path.join(ROOT, "examples", code + ".blend"), link=False) as (src, dst):
        dst.node_groups = list(src.node_groups)
    g = dst.node_groups[0]
    g.use_fake_user = True  # kept by undo
    return g.name


def editor():
    """(window, area, region) of the node editor (the largest area, made one)."""
    win = bpy.context.window_manager.windows[0]
    area = next((a for a in win.screen.areas if a.type == "NODE_EDITOR"), None)
    if area is None:
        area = max(win.screen.areas, key=lambda a: a.width * a.height)
        area.ui_type = "GeometryNodeTree"
    return win, area, next(r for r in area.regions if r.type == "WINDOW")


def override():
    """A context override for the node editor."""
    win, area, region = editor()
    return bpy.context.temp_override(window=win, area=area, region=region)


def show(name):
    """Show group `name` in the node editor."""
    sp = editor()[1].spaces.active
    sp.pin = True
    sp.node_tree = bpy.data.node_groups[name]


def state(names):
    """What a sort changes, for the trees `names`: node and reroute positions and links."""
    from nodefmt import api, check

    return {n: (api._signature(bpy.data.node_groups[n]), check.fingerprint(bpy.data.node_groups[n])) for n in names}


def wait_job(ui, seen, press_esc_after=None):
    """Wait for the running sort to end, keeping each progress text and factor; press Esc
    after `press_esc_after` progress updates (None: never)."""
    for _ in range(4000):
        job = ui._JOB["job"]
        if job is None:
            return
        if not seen or seen[-1] != (job.text, job.factor):
            seen.append((job.text, job.factor))
        if press_esc_after is not None and len(seen) >= press_esc_after:
            editor()[0].event_simulate(type="ESC", value="PRESS")
            press_esc_after = None
        yield 0.02


def run():
    """The tests (a generator: the timer lets Blender run in between)."""
    from nodefmt import ui

    bpy.context.preferences.view.ui_scale = 1.0  # in memory only
    ui.register()
    names = [append(c) for c in EXAMPLES]
    editor()
    yield 0.5
    show(names[1])  # NF032: a zone, so the layout has two containers
    yield 0.3
    with override():
        bpy.ops.ed.undo_push(message="test start")
    start = state(names)

    # Sort Current Tree with progress, then one undo step
    seen = []
    every = []  # the text after every step: the layout of a small tree can run between two samples
    step = ui.SortJob.step

    def logged(job):
        """SortJob.step, keeping the progress text."""
        more = step(job)
        every.append(job.text)
        return more

    ui.SortJob.step = logged
    with override():
        r = bpy.ops.node.nodefmt_sort_tree("INVOKE_DEFAULT", True)
    test("sort current tree starts", r == {"RUNNING_MODAL"}, str(r))
    yield from wait_job(ui, seen)
    ui.SortJob.step = step
    after = state(names)
    test("sort current tree sorts", after[names[1]][0] != start[names[1]][0] and after[names[0]] == start[names[0]])
    test("logic unchanged", after[names[1]][1] == start[names[1]][1])
    texts = [t for t, _ in seen]
    pattern = re.compile(r"Tree 1/1 .+: pass \d+ \(of at most \d+\), .+ \(step \d+/\d+\)$")
    test(
        "progress shown",
        len(seen) >= 3 and all(pattern.match(t) for t in texts[1:]),
        f"{len(seen)} updates, e.g. {texts[len(texts) // 2]!r}",
    )
    factors = [f for _, f in seen]
    test("progress never goes back", factors == sorted(factors), f"{factors[0]:.2f} .. {factors[-1]:.2f}")
    test("layout steps counted", any(re.search(r"layout \d+/\d+", t) for t in every))
    test("status bar cleared", ui._JOB["job"] is None)
    with override():
        bpy.ops.ed.undo()
    yield 0.3
    test("one undo step puts the tree back", state(names) == start)

    # Sort All Trees, cancelled with Esc after a few steps: everything is put back
    seen = []
    with override():
        r = bpy.ops.node.nodefmt_sort_all("INVOKE_DEFAULT", True)
    test("sort all starts", r == {"RUNNING_MODAL"}, str(r))
    yield from wait_job(ui, seen, press_esc_after=8)
    test("Esc cancels", ui._JOB["job"] is None and len(seen) >= 8, f"{len(seen)} updates, last {seen[-1][0]!r}")
    test("Esc puts every tree back", state(names) == start)

    # Sort All Trees to the end, then undo
    seen = []
    with override():
        r = bpy.ops.node.nodefmt_sort_all("INVOKE_DEFAULT", True)
    yield from wait_job(ui, seen)
    after = state(names)
    test("sort all sorts every tree", all(after[n][0] != start[n][0] for n in names))
    test("sort all shows each tree", all(any(t.startswith(f"Tree {k}/") for t, _ in seen) for k in (1, 2, 3)))
    with override():
        bpy.ops.ed.undo()
    yield 0.3
    test("one undo step puts every tree back", state(names) == start)

    # Sort Selection (the frame saved selected in examples/selection.blend): one undo step
    sel = append("selection")
    show(sel)
    yield 0.3
    with override():
        bpy.ops.ed.undo_push(message="before selection")
    before = state([sel])
    with override():
        r = bpy.ops.node.nodefmt_sort_selection("INVOKE_DEFAULT", True)
    yield 0.3
    test("sort selection", r == {"FINISHED"} and state([sel])[sel][0] != before[sel][0], str(r))
    test("sort selection keeps the logic", state([sel])[sel][1] == before[sel][1])
    with override():
        bpy.ops.ed.undo()
    yield 0.3
    test("one undo step puts the selection back", state([sel]) == before)

    # Check: results by rule, each place selected and framed in turn, marks in the editor
    yield from check_tests(ui)

    # scripts: EXEC_DEFAULT sorts at once
    with override():
        r = bpy.ops.node.nodefmt_sort_all("EXEC_DEFAULT", True)
    test("sort all from a script", r == {"FINISHED"} and state(names) != start, str(r))

    # A pinned editor inside a group that a modifier uses: the path and the pin come back
    yield from pinned_path_tests(ui, names[1])
    show(names[1])
    yield 0.3
    yield from collapse_tests()

    # A frame with the same nodes as a zone, around another one
    yield from frame_zone_tests()

    # Capture Tree: at two UI scales, the selection, no undo step, Esc
    yield from capture_tests(ui)
    ui.unregister()


def pinned_path_tests(ui, child):
    """Sort Current Tree in an editor pinned to a group path (parent > child) where the parent is
    a modifier's tree: the sort shows the child through the modifier (unpinned) and must put the
    path and the pin back, and the editor must still draw."""
    parent = bpy.data.node_groups.new("Pinned Parent", "GeometryNodeTree")
    parent.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    group = parent.nodes.new("GeometryNodeGroup")
    group.node_tree = bpy.data.node_groups[child]
    host = bpy.data.objects.new("Pinned Host", bpy.data.meshes.new("Pinned Host"))
    bpy.context.scene.collection.objects.link(host)
    host.modifiers.new("Pinned", "NODES").node_group = parent
    sp = editor()[1].spaces.active
    for mode in ("INVOKE_DEFAULT", "EXEC_DEFAULT"):
        sp.pin = True
        sp.node_tree = parent
        sp.path.append(bpy.data.node_groups[child], node=group)
        yield 0.3
        with override():
            r = bpy.ops.node.nodefmt_sort_tree(mode, True)
        yield from wait_job(ui, [])
        path = [p.node_tree.name if p.node_tree else None for p in sp.path]
        test(
            f"pinned group path kept ({mode})",
            r != {"CANCELLED"} and path == [parent.name, child] and sp.pin,
            f"{path}, pin {sp.pin}",
        )
        with override():
            bpy.ops.wm.redraw_timer(type="DRAW_WIN", iterations=2)
        test(f"editor draws after the sort ({mode})", True)  # a broken path crashes Blender here
    sp.pin = False
    bpy.data.objects.remove(host)
    bpy.data.node_groups.remove(parent)


def hidden(nt):
    """{node name: (names of its hidden inputs, names of its hidden outputs)} of the nodes with
    a hidden socket that is available."""
    out = {}
    for n in nt.nodes:
        ins = sorted(s.name for s in n.inputs if s.hide and s.enabled)
        outs = sorted(s.name for s in n.outputs if s.hide and s.enabled)
        if ins or outs:
            out[n.name] = (ins, outs)
    return out


def collapse_tests():
    """Collapse Sockets and Expand Sockets: what stays, the keep list, the selection, undo; a
    sort with NF050, and a snapshot that puts the sockets back."""
    from nodefmt import api, check, collapse, rules
    from nodefmt.draw import Editor

    nt = bpy.data.node_groups.new("collapse", "GeometryNodeTree")
    nt.use_fake_user = True
    nt.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    nt.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    nt.interface.new_socket("Level", in_out="OUTPUT", socket_type="NodeSocketFloat")
    nt.interface.new_socket("Other", in_out="OUTPUT", socket_type="NodeSocketFloat")
    gi = nt.nodes.new("NodeGroupInput")
    tr = nt.nodes.new("GeometryNodeTransform")
    ray = nt.nodes.new("GeometryNodeRaycast")
    loose = nt.nodes.new("GeometryNodeMeshToPoints")  # nothing linked out: its outputs are left
    go = nt.nodes.new("NodeGroupOutput")
    inner = bpy.data.node_groups.new("collapse inner", "GeometryNodeTree")
    inner.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group = nt.nodes.new("GeometryNodeGroup")
    group.node_tree = inner
    group.location = (300, -400)
    big = nt.nodes.new("GeometryNodeTransform")
    big.location = (600, -400)
    big.inputs["Scale"].default_value = (2.0, 2.0, 2.0)
    mix = nt.nodes.new("ShaderNodeMix")  # Factor 1, as a new node has it: not a scale, stays
    mix.location = (1500, -400)
    zero = nt.nodes.new("ShaderNodeMath")  # 0 where a new node has 0.5: set by hand, stays
    zero.location = (1800, -400)
    zero.inputs[0].default_value = 0.0
    one = nt.nodes.new("ShaderNodeMath")  # 1 where a new node has 0.5: stays
    one.location = (900, -400)
    one.inputs[0].default_value = 1.0
    tube = nt.nodes.new("GeometryNodeCurveToMesh")  # Miter Scale off: its limit is not used
    tube.location = (0, -400)
    text = nt.nodes.new("FunctionNodeFormatString")
    empty = nt.nodes.new("FunctionNodeFormatString")
    for k, n in enumerate((gi, tr, ray, go, loose, text, empty)):
        n.location = (k * 240, 0)
    text.inputs["Format"].default_value = "{} m"
    empty.inputs["Format"].default_value = ""
    go.inputs["Other"].default_value = 5.0  # a value on the Group Output: stays, whatever it is
    nt.interface.new_socket("Seven", in_out="OUTPUT", socket_type="NodeSocketFloat").default_value = 7.0
    go.inputs["Seven"].default_value = 7.0  # the interface's default: stays too
    nt.interface.new_socket("Spare", in_out="OUTPUT", socket_type="NodeSocketGeometry")  # no value: goes
    idle = nt.nodes.new("NodeGroupInput")  # nothing linked: every output goes all the same
    idle.location = (1200, -400)
    nt.links.new(gi.outputs[0], tr.inputs[0])
    nt.links.new(tr.outputs[0], ray.inputs["Target Geometry"])
    nt.links.new(tr.outputs[0], go.inputs[0])
    nt.links.new(ray.outputs["Hit Distance"], loose.inputs["Radius"])
    # commutative pairs with one input linked and the other left as a new node has it
    equal = nt.nodes.new("FunctionNodeCompare")
    equal.data_type, equal.operation = "STRING", "EQUAL"
    both = nt.nodes.new("FunctionNodeBooleanMath")
    length = nt.nodes.new("FunctionNodeStringLength")
    add = nt.nodes.new("FunctionNodeIntegerMath")
    for k, n in enumerate((equal, both, length, add)):
        n.location = (2100 + k * 240, -400)
    nt.links.new(text.outputs[0], equal.inputs["A"])
    nt.links.new(equal.outputs[0], both.inputs[0])
    nt.links.new(text.outputs[0], length.inputs[0])
    nt.links.new(length.outputs[0], add.inputs[0])
    show(nt.name)
    yield 0.3
    fp = check.fingerprint(nt)
    with override():
        r = bpy.ops.node.nodefmt_collapse_sockets()
    h = hidden(nt)
    test(
        "collapse hides the unused inputs",
        r == {"FINISHED"} and {"Translation", "Rotation", "Mode"} <= set(h.get(tr.name, ([],))[0]),
        str(h.get(tr.name)),
    )
    test(
        "collapse keeps a value that is not zero",
        not big.inputs["Scale"].hide  # 2, 2, 2
        and not ray.inputs["Ray Direction"].hide  # 0, 0, -1: what a new node has, and still shown
        and not ray.inputs["Ray Length"].hide
        and not go.inputs["Other"].hide,
        str(h),
    )
    test(
        "collapse hides a scale of 1 a new node has",
        tr.inputs["Scale"].hide and tube.inputs["Scale"].hide and not one.inputs["Value"].hide,
        str((h.get(tr.name), h.get(tube.name), h.get(one.name))),
    )
    test(
        "collapse on the Group Input and Output",
        all(s.hide for s in idle.outputs)
        and not any(go.inputs[k].hide for k in ("Level", "Other", "Seven"))
        and go.inputs["Spare"].hide,
        str((h.get(idle.name), h.get(go.name))),
    )
    test(
        "collapse keeps a zero set by hand and a 1 that is not a scale",
        not zero.inputs[0].hide and not next(s for s in mix.inputs if s.enabled and s.name == "Factor").hide,
        str((h.get(zero.name), h.get(mix.name))),
    )
    test("collapse hides a zero", ray.inputs["Attribute"].hide, str(h))
    test("collapse hides a menu left as it was", ray.inputs["Interpolation"].hide, str(h.get(ray.name)))
    test(
        "collapse keeps a text, hides an empty one",
        not text.inputs["Format"].hide and empty.inputs["Format"].hide,
        str((h.get(text.name), h.get(empty.name))),
    )
    test(
        "collapse hides the inputs of a panel switched off",
        tube.inputs["Miter Scale Limit"].hide and tube.inputs["Miter Scale"].hide,
        str(h.get(tube.name)),
    )
    test("collapse hides the options of a group node", not group.show_options and tr.show_options)
    unused = sorted(s.name for s in ray.outputs if s.enabled and not s.is_linked)
    test(
        "collapse hides the unused outputs",
        unused and h.get(ray.name, ([], []))[1] == unused and not any(s.hide for s in loose.outputs),
        str(h.get(ray.name)),
    )
    pairs = [n.name for n in (equal, both, add) if any(s.hide for s in n.inputs if s.enabled)]
    test("collapse hides the free input of a commutative pair", len(pairs) == 3, str(pairs))
    test("collapse changes only what is hidden", not check.diff(check.shown(fp), check.shown(check.fingerprint(nt))))
    test("collapse twice changes nothing", collapse.plan(nt) == [])
    test("no scratch tree is left", collapse.SCRATCH not in bpy.data.node_groups)
    with override():
        r = bpy.ops.node.nodefmt_expand_sockets()
    test("expand shows every socket", r == {"FINISHED"} and hidden(nt) == {}, str(hidden(nt)))
    test("expand shows the options of a group node", group.show_options)
    test("expand puts the logic back", not check.diff(fp, check.fingerprint(nt)))

    # the keep list, and only the selected nodes
    collapse.collapse(nt, ["Transform Geometry.Translation", "is hit"])
    test(
        "the keep list",
        not tr.inputs["Translation"].hide and tr.inputs["Rotation"].hide and not ray.outputs["Is Hit"].hide,
    )
    collapse.expand(nt)
    for n in nt.nodes:
        n.select = n.name == ray.name
    with override():
        bpy.ops.node.nodefmt_collapse_sockets(selected_only=True)
    test("collapse the selection only", set(hidden(nt)) == {ray.name}, str(sorted(hidden(nt))))
    collapse.expand(nt)

    # undo
    with override():
        bpy.ops.ed.undo_push(message="before collapse")
    with override():
        bpy.ops.node.nodefmt_collapse_sockets("EXEC_DEFAULT", True)
    yield 0.3
    done = bool(hidden(bpy.data.node_groups["collapse"]))
    with override():
        bpy.ops.ed.undo()
    yield 0.3
    nt = bpy.data.node_groups["collapse"]
    test("one undo step shows the sockets again", done and hidden(nt) == {}, str(hidden(nt)))

    # a sort with NF050 collapses first; a snapshot puts the sockets back
    show(nt.name)
    yield 0.3
    ed = Editor(editor()[1])
    try:
        cfg = rules.Config(rules.DEFAULT | {"NF050"})
        found = {v.code for v in api.check_tree(nt, "relayout", ed, cfg)}
        test("check reports NF050", "NF050" in found, ", ".join(sorted(found)))
        fp = check.fingerprint(nt)
        snap = check.Snapshot(nt)
        api.format_tree(nt, "relayout", ed, cfg=cfg)
        ed.show(nt)
        test("a sort with NF050 collapses", nt.nodes["Transform Geometry"].inputs["Translation"].hide)
        found = {v.code for v in api.check_tree(nt, "relayout", ed, cfg)}
        test("no problems after the sort", not found, ", ".join(sorted(found)))
        snap.restore(nt, ed)
        test(
            "a snapshot puts the sockets and the options back",
            not check.diff(fp, check.fingerprint(nt)) and nt.nodes["Group"].show_options,
        )
        api.format_tree(nt, "relayout", ed, cfg=rules.Config())
        left = {k: v for k, v in hidden(nt).items() if nt.nodes[k].bl_idname != "NodeGroupInput"}  # NF010 hides those
        test("a sort without NF050 hides nothing", left == {}, str(left))
    finally:
        ed.close()
    bpy.data.node_groups.remove(nt)
    bpy.data.node_groups.remove(bpy.data.node_groups["collapse inner"])


def frame_zone_tests():
    """A frame with the same nodes as a zone, around a frame with the same nodes as an inner zone:
    the sort nests them frame, zone, frame, zone and does not fail."""
    from nodefmt import api, check
    from nodefmt.draw import Editor

    nt = bpy.data.node_groups.new("frame zone", "GeometryNodeTree")
    nt.use_fake_user = True
    nt.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    cube = nt.nodes.new("GeometryNodeMeshCube")
    sim_in = nt.nodes.new("GeometryNodeSimulationInput")
    sim_out = nt.nodes.new("GeometryNodeSimulationOutput")
    sim_in.pair_with_output(sim_out)
    subdivide = nt.nodes.new("GeometryNodeSubdivideMesh")
    rep_in = nt.nodes.new("GeometryNodeRepeatInput")
    rep_out = nt.nodes.new("GeometryNodeRepeatOutput")
    rep_in.pair_with_output(rep_out)
    move = nt.nodes.new("GeometryNodeSetPosition")
    go = nt.nodes.new("NodeGroupOutput")
    outer = nt.nodes.new("NodeFrame")
    inner = nt.nodes.new("NodeFrame")
    inner.parent = outer
    for n in (sim_in, sim_out, subdivide):
        n.parent = outer
    for n in (rep_in, rep_out, move):
        n.parent = inner
    chain = (cube, sim_in, subdivide, rep_in, move, rep_out, sim_out, go)
    for k, (a, b) in enumerate(itertools.pairwise(chain)):
        geometry = [next(s for s in sockets if s.type == "GEOMETRY") for sockets in (a.outputs, b.inputs)]
        nt.links.new(*geometry)
        b.location = (250 * k, -120 * (k % 3))
    show(nt.name)
    yield 0.3
    ed = Editor(editor()[1])
    try:
        fp = check.fingerprint(nt)
        error = ""
        try:
            api.format_tree(nt, "relayout", ed)
        except api.LogicChanged as e:
            error = str(e)
        test("a frame with the nodes of a zone, around another, is sorted", not error, error)
        test("that sort keeps the logic", not check.diff(fp, check.fingerprint(nt)))
        found = {v.code for v in api.check_tree(nt, "relayout", ed)}
        test("no problems after that sort", not found, ", ".join(sorted(found)))
    finally:
        ed.close()
    bpy.data.node_groups.remove(nt)


def check_tests(ui):
    """Check, Show Violation (select, frame, cycle), the overlay, a stale result, no problems."""
    name = append("NF004")  # two NF004 places, plus NF034, NF010 and not formatted
    show(name)
    yield 0.3
    nt = bpy.data.node_groups[name]
    with override():
        r = bpy.ops.node.nodefmt_check()
    found = [v.code for v in ui._LAST["violations"]]
    test(
        "check finds the rule",
        r == {"FINISHED"} and found.count("NF004") == 2 and "NF900" in found,
        ", ".join(sorted(set(found))),
    )
    test("every place has nodes or a point", all(v.nodes or (v.x, v.y) != (0.0, 0.0) for v in ui._LAST["violations"]))
    region = editor()[2]
    shown = []
    for _ in range(3):
        before = tuple(region.view2d.view_to_region(0, 0, clip=False))
        with override():
            r = bpy.ops.node.nodefmt_show_violation(code="NF004")
        yield 0.2
        selected = {n.name for n in nt.nodes if n.select}
        shown.append((r, ui._LAST["shown"], selected, before != tuple(region.view2d.view_to_region(0, 0, clip=False))))
    test(
        "show selects the place",
        all(
            r == {"FINISHED"} and "Group Input" in sel and any(nt.nodes[k].bl_idname == "NodeReroute" for k in sel)
            for r, _, sel, _ in shown
        ),
        str([sorted(s) for _, _, s, _ in shown][:1]),
    )
    test("show frames the place", any(moved for _, _, _, moved in shown))
    test(
        "show cycles through the places",
        shown[0][1] != shown[1][1] and shown[2][1] == shown[0][1],
        str([k for _, k, _, _ in shown]),
    )
    calls = []

    def probe():
        """Run the overlay's draw function and keep the outcome."""
        try:
            ui._draw_overlay()
            calls.append("ok")
        except Exception as e:  # noqa: BLE001 - the outcome is what is tested
            calls.append(repr(e))

    handle = bpy.types.SpaceNodeEditor.draw_handler_add(probe, (), "WINDOW", "POST_PIXEL")
    with override():
        bpy.ops.wm.redraw_timer(type="DRAW_WIN", iterations=1)
    bpy.types.SpaceNodeEditor.draw_handler_remove(handle, "WINDOW")
    test("overlay draws", calls and all(c == "ok" for c in calls), str(calls[:2]))
    with override():
        test("result is current", ui.checked(bpy.context) is not None)
    nt.nodes["Group Input"].location.x += 40
    with override():
        test("result is stale after an edit", ui.checked(bpy.context) is None)
        test("show is off when stale", not bpy.ops.node.nodefmt_show_violation.poll())
        bpy.ops.node.nodefmt_sort_tree("EXEC_DEFAULT", True)
        bpy.ops.node.nodefmt_check()
    test("no problems after a sort", ui._LAST["violations"] == [], ", ".join(v.code for v in ui._LAST["violations"]))


def editor_state():
    """What a capture changes in the editor and must put back: the view (where view point
    (0, 0) is, region pixels per view unit), the region size, regions, overlays, maximised."""
    win, area, region = editor()
    v = region.view2d
    x0, y0 = v.view_to_region(0, 0, clip=False)
    x1, y1 = v.view_to_region(100000, 100000, clip=False)
    sp = area.spaces.active
    flags = (
        region.width,
        region.height,
        sp.show_region_header,
        sp.show_region_toolbar,
        sp.show_region_ui,
        sp.overlay.show_context_path,
        win.screen.name,
        win.screen.show_fullscreen,
        bpy.context.window_manager.nodefmt_overlay,
        len(bpy.context.window_manager.windows),
    )
    return (x0, y0, (x1 - x0) / 100000, (y1 - y0) / 100000), flags


def same_editor(a, b):
    """True if two editor_state() results match: the view within 2 pixels and 0.01% zoom."""
    (ax, ay, azx, azy), fa = a
    (bx, by, bzx, bzy), fb = b
    return (
        fa == fb and abs(ax - bx) <= 2 and abs(ay - by) <= 2 and abs(azx / bzx - 1) < 1e-4 and abs(azy / bzy - 1) < 1e-4
    )


def wait_capture(ui, esc_at=None):
    """Wait for the running capture to end; press Esc once tile `esc_at` is being taken."""
    for _ in range(3000):
        job = ui._CAPTURE["job"]
        if job is None:
            return
        if esc_at is not None and f"tile {esc_at}/" in job.text:
            editor()[0].event_simulate(type="ESC", value="PRESS")
            esc_at = None
        yield 0.02


def tree_state(nt):
    """Positions, logic, selection and locations of a tree (what a capture must not change)."""
    from nodefmt import api, check

    return (
        api._signature(nt),
        check.fingerprint(nt),
        {n.name: n.select for n in nt.nodes},
        {n.name: tuple(n.location) for n in nt.nodes},
    )


def capture_tests(ui):
    """Capture Tree on an example with a zone, at UI scales 1.0 and 1.4: an image of a plausible
    size made of tiles that line up, the tree, its selection and the editor as they were, no undo
    step; Esc cancels, writes nothing and puts the editor back."""
    import shutil
    import tempfile

    from nodefmt import capture

    tmp = tempfile.mkdtemp(prefix="nodefmt-test-")
    s = bpy.context.window_manager.nodefmt_capture
    s.margin, s.scope, s.clipboard, s.open_image = 40, "TREE", False, False
    name = append("NF032")
    for scale in (1.0, 1.4):
        bpy.context.preferences.view.ui_scale = scale  # in memory only
        show(name)
        yield 0.5
        nt = bpy.data.node_groups[name]
        for n in nt.nodes:
            n.select = n.name == "Group Input"
        bpy.context.window_manager.nodefmt_overlay = True
        tree, ed = tree_state(nt), editor_state()
        s.zoom = 2.0
        s.filepath = os.path.join(tmp, f"capture-{scale:g}.png")
        with override():
            r = bpy.ops.node.nodefmt_capture_tree("INVOKE_DEFAULT")
        job = ui._CAPTURE["job"]
        yield from wait_capture(ui)
        ok = r == {"RUNNING_MODAL"} and os.path.exists(s.filepath)
        w, h = capture.png_size(s.filepath) if ok else (0, 0)
        ui_s = bpy.context.preferences.system.ui_scale
        xs = [x for n in nt.nodes for x in (n.location_absolute.x, n.location_absolute.x + n.dimensions.x / ui_s)]
        ys = [y for n in nt.nodes for y in (n.location_absolute.y, n.location_absolute.y - n.dimensions.y / ui_s)]
        ew, eh = (max(xs) - min(xs)) * 2.0 + 80, (max(ys) - min(ys)) * 2.0 + 80  # nodes, zoom, margins
        extra = 2 * (capture.ZONE_EDGE + capture.BADGES) * 2.0 + 4  # zone outlines and badges
        test(
            f"capture at UI scale {scale:g}",
            ok and job.tiles > 1 and ew <= w <= ew + extra and eh <= h <= eh + extra,
            f"{w} x {h} px, expected about {ew:.0f} x {eh:.0f}, {job.tiles} tiles",
        )
        test(
            f"capture tiles line up at UI scale {scale:g}",
            job.matches and all(m is None or m <= capture.MATCH for _, _, m in job.matches),
            str([(dx, dy, None if m is None else round(m, 4)) for dx, dy, m in job.matches]),
        )
        test(f"capture keeps the tree and its selection at UI scale {scale:g}", tree_state(nt) == tree)
        test(
            f"capture puts the editor back at UI scale {scale:g}",
            same_editor(editor_state(), ed),
            f"{ed} -> {editor_state()}",
        )
    bpy.context.preferences.view.ui_scale = 1.0
    show(name)
    yield 0.5
    nt = bpy.data.node_groups[name]

    # only the selection: one node, with the margins
    for n in nt.nodes:
        n.select = n.name == "Group Input"
    s.scope, s.zoom, s.filepath = "SELECTION", 1.0, os.path.join(tmp, "selection.png")
    ed = editor_state()
    with override():
        r = bpy.ops.node.nodefmt_capture_tree("EXEC_DEFAULT")  # at once, not maximised
    w, h = capture.png_size(s.filepath) if r == {"FINISHED"} else (0, 0)
    want = nt.nodes["Group Input"].dimensions.x + 80 + 2 * capture.ZONE_EDGE
    test("capture the selection", r == {"FINISHED"} and abs(w - want) <= 4, f"{w} x {h} px, width {want:.0f} expected")
    yield 0.3
    test("capture from a script puts the editor back", same_editor(editor_state(), ed), f"{ed} -> {editor_state()}")
    s.scope = "TREE"

    # no undo step: Ctrl+Z after a capture undoes what came before it
    node = nt.nodes["Group Input"]
    old = tuple(node.location)
    with override():
        bpy.ops.ed.undo_push(message="before move")
    node.location.x += 100
    with override():
        bpy.ops.ed.undo_push(message="moved")
    s.filepath = os.path.join(tmp, "undo.png")
    with override():
        bpy.ops.node.nodefmt_capture_tree("INVOKE_DEFAULT")
    yield from wait_capture(ui)
    with override():
        bpy.ops.ed.undo()
    yield 0.3
    nt = bpy.data.node_groups[name]
    test("capture adds no undo step", tuple(nt.nodes["Group Input"].location) == old)

    # Esc while the tiles are taken: nothing written, the editor and the tree as they were
    show(name)
    yield 0.3
    nt = bpy.data.node_groups[name]
    tree, ed = tree_state(nt), editor_state()
    s.zoom, s.filepath = 4.0, os.path.join(tmp, "esc.png")
    with override():
        bpy.ops.node.nodefmt_capture_tree("INVOKE_DEFAULT")
    job = ui._CAPTURE["job"]
    yield from wait_capture(ui, esc_at=2)
    test(
        "Esc cancels the capture",
        ui._CAPTURE["job"] is None and not os.path.exists(s.filepath) and not job.done and job.tiles > 2,
        f"{job.tiles} tiles, last {job.text!r}",
    )
    test(
        "Esc puts the editor and the tree back",
        same_editor(editor_state(), ed) and tree_state(nt) == tree,
        f"{ed} -> {editor_state()}",
    )
    shutil.rmtree(tmp, ignore_errors=True)


GEN = run()


def tick():
    """Advance the tests; quit at the end with the exit code."""
    try:
        return next(GEN)
    except StopIteration:
        pass
    except BaseException:  # noqa: BLE001 - any error must still quit Blender
        traceback.print_exc()
        RESULTS.append(False)
    failed = RESULTS.count(False)
    print(f"{len(RESULTS) - failed} of {len(RESULTS)} tests pass", flush=True)
    sys.stdout.flush()
    os._exit(1 if failed or not RESULTS else 0)


bpy.app.timers.register(tick, first_interval=0.5)
