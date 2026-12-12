# SPDX-License-Identifier: GPL-3.0-or-later
"""Collapse nodes: hide the sockets a node does not use (NF050 collapsed-sockets).

What Ctrl+H does on a node, for a whole tree, but a socket that says something stays:

- a linked socket;
- an input with a value: a number or a vector, unless it changes nothing and a new node has it
  too: a zero, or a scale of 1 (the Scale 1, 1, 1 of a Transform Geometry) and a checkbox that
  starts ticked. So the Ray Direction 0, 0, -1 and the Ray Length 100 of a Raycast stay, though
  a new node has them, and so does a zero set by hand where a new node has something else (the
  Factor 0 of a Mix, a Scale of 0, 0, 0). A text stays unless it is empty. A hidden input still
  feeds its value to the node;
- an input of another type (a menu, a colour, an object) that was changed: it differs from the
  value a new node of that type has;
- a socket named in the keep list (KEEP, plus `collapse-keep` in nodefmt.toml or the add-on
  preferences).

Hidden: every other input and, on a node with a linked output, every unlinked output. The outputs
of a node with no linked output are left as they are (hiding them all leaves nothing to link).
The Group Input and the Group Output always show only what is used: a Group Input hides every
unlinked output, and a Group Output keeps an unlinked input only if its value was set by hand
(it is not the default of the group's interface).
A group node also hides its options (Blender's Show/Hide Node Options): the row with the group's
name, its users, fake user and asset marks. Expand shows them again.

Sockets that are not available for the node's mode are not touched. The inputs of a panel that is
switched off by its checkbox (the Miter Scale Limit of a Curve to Mesh with Miter Scale off) are
hidden whatever their value: the node does not use them.

The values a new node has come from one of the same type and options, made in a scratch tree
that is removed again; for a group node and the Group Output, from the group's interface. A
socket the new node does not have (an item added to a zone, a Capture Attribute, ...) counts as
changed when its value is not zero.
"""

import contextlib

import bpy

SKIP = ("NodeFrame", "NodeReroute")
GROUP_OUTPUT = "NodeGroupOutput"
GROUP_INPUT = "NodeGroupInput"
SCRATCH = ".nodefmt_defaults"
TOL = 1e-6
# sockets shown on every tree, in the form of `collapse-keep` (see patterns())
KEEP = ()
# node properties that never change a node's sockets or their default values
NOT_OPTIONS = {
    "name",
    "label",
    "hide",
    "mute",
    "select",
    "show_options",
    "show_preview",
    "show_texture",
    "use_custom_color",
    "is_active_output",
    "warning_propagation",
    "color_tag",
}


# built-in nodes with a panel that a checkbox switches on: {node type: {checkbox: its other inputs}},
# by socket identifier (Blender does not say which sockets of a built-in node are in a panel)
TOGGLES = {"GeometryNodeCurveToMesh": {"Miter Scale": ("Miter Scale Limit",)}}


def _toggles(n):
    """{checkbox identifier: identifiers of the other inputs of its panel} of node n: TOGGLES for
    a built-in node, the panels with a toggle of the group's interface for a group node."""
    tree = n.node_tree if is_group(n) else None
    if tree is None:
        return TOGGLES.get(n.bl_idname, {})
    socks = [i for i in tree.interface.items_tree if i.item_type == "SOCKET" and i.in_out == "INPUT"]
    out = {}
    for t in socks:
        if not getattr(t, "is_panel_toggle", False):
            continue
        inside = []
        for i in socks:
            p = i.parent
            while p is not None and p != t.parent:  # also in a panel within the panel
                p = p.parent
            if p is not None and i != t:
                inside.append(i.identifier)
        out[t.identifier] = tuple(inside)
    return out


def switched_off(n):
    """The identifiers of the inputs of node n that sit in a panel whose checkbox is off (and not
    linked): the node does not use them."""
    off = set()
    for toggle, inside in _toggles(n).items():
        t = next((s for s in n.inputs if s.identifier == toggle), None)
        if t is not None and not t.is_linked and not getattr(t, "default_value", True):
            off.update(inside)
    return off


def is_group(n):
    """True for a group node (Geometry Nodes, shader or compositor)."""
    return n.bl_idname.endswith("NodeGroup") and hasattr(n, "node_tree")


def patterns(keep):
    """The keep list as [(node, socket)], lower case. An entry is "Node.Socket" or "Socket" (any
    node); Node is a node's type (GeometryNodeTransform) or its name in the Add menu (Transform
    Geometry), Socket a socket's name or identifier; "*" stands for any."""
    out = []
    for p in list(KEEP) + list(keep or ()):
        p = p.strip()
        if not p:
            continue
        node, dot, sock = p.partition(".")
        if not dot:
            node, sock = "*", node
        out.append((node.strip().lower(), sock.strip().lower()))
    return out


def _kept(n, s, pats):
    """True if socket s of node n is in the keep list."""
    for node, sock in pats:
        if node not in ("*", n.bl_idname.lower(), n.bl_label.lower()):
            continue
        if sock in ("*", s.name.lower(), s.identifier.lower()):
            return True
    return False


def _plain(v):
    """A value as plain data: a number, string, None, a tuple of numbers, or the ID block."""
    if isinstance(v, (int, float, bool, str)) or v is None or hasattr(v, "bl_rna"):
        return v
    try:
        return tuple(float(x) for x in v)
    except (TypeError, ValueError):
        return repr(v)


def _same(a, b):
    """True if two plain values are equal (numbers within TOL)."""
    if isinstance(a, tuple) and isinstance(b, tuple):
        return len(a) == len(b) and all(abs(x - y) <= TOL for x, y in zip(a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= TOL
    return a == b


def _zero(v):
    """True for the value an added socket starts with: 0, False, empty text, no data-block."""
    if isinstance(v, tuple):
        return all(abs(x) <= TOL for x in v)
    return v is None or v in (0, "")


def _options(n):
    """The properties of node n that may change its sockets: {name: value} of every writable
    enum, boolean and integer property."""
    out = {}
    for p in n.bl_rna.properties:
        k = p.identifier
        if p.is_readonly or p.type not in ("ENUM", "BOOLEAN", "INT") or k in NOT_OPTIONS or k.startswith("bl_"):
            continue
        v = getattr(n, k)
        out[k] = set(v) if isinstance(v, set) else _plain(v)
    return out


class Defaults:
    """The default value of each input of a node, by socket identifier (see the module
    docstring). Use as a context manager: the scratch tree is removed on exit."""

    def __init__(self, nt):
        """For the nodes of tree nt."""
        self.nt = nt
        self.scratch = None
        self.cache = {}

    def __enter__(self):
        """Nothing is made until a node needs it."""
        return self

    def __exit__(self, *exc):
        """Remove the scratch tree."""
        if self.scratch is not None:
            bpy.data.node_groups.remove(self.scratch)
            self.scratch = None
        return False

    @staticmethod
    def _interface(tree, in_out):
        """{identifier: default} of the interface sockets of a group, one direction."""
        out = {}
        for i in tree.interface.items_tree:
            if i.item_type == "SOCKET" and i.in_out == in_out:
                out[i.identifier] = _plain(getattr(i, "default_value", None))
        return out

    def of(self, n):
        """{identifier: default value} of the inputs of node n, or None if it is not known (a
        node that cannot be made in a scratch tree)."""
        if n.bl_idname == GROUP_OUTPUT:
            return self._interface(self.nt, "OUTPUT")
        if is_group(n):
            return self._interface(n.node_tree, "INPUT") if n.node_tree else {}
        opts = _options(n)
        key = (n.bl_idname, repr(sorted(opts.items(), key=lambda kv: kv[0])))
        if key not in self.cache:
            self.cache[key] = self._new(n.bl_idname, opts)
        return self.cache[key]

    def _new(self, kind, opts):
        """The defaults of a new node of type `kind` with the options opts."""
        try:
            if self.scratch is None:
                self.scratch = bpy.data.node_groups.new(SCRATCH, self.nt.bl_idname)
            ref = self.scratch.nodes.new(kind)
        except Exception:  # noqa: BLE001 - whatever stops Blender making the node: not known
            return None
        for _ in range(2):  # twice: an option may only be valid once another is set
            for k, v in opts.items():
                # an option may not apply to a new node (an enum item of a socket that is not there)
                with contextlib.suppress(AttributeError, TypeError, ValueError, RuntimeError):
                    if getattr(ref, k) != v:
                        setattr(ref, k, v)
        out = {s.identifier: _plain(getattr(s, "default_value", None)) for s in ref.inputs}
        self.scratch.nodes.remove(ref)
        return out


# socket types whose value says something even when a new node starts with it (the Ray Direction
# 0, 0, -1 of a Raycast stays on screen), unless it is a value that changes nothing: see _changed
PLAIN = ("VALUE", "INT", "BOOLEAN", "VECTOR", "ROTATION", "STRING")


def _unit(s):
    """True for an input where 1 changes nothing: a scale (a number or vector with Scale in its
    name: Scale, Offset Scale) or a checkbox. At 1 it is hidden if a new node has that value. Any
    other 1 says something: a Max of 1, a Density of 1, a Radius of 1 m, the Factor of a Mix."""
    return s.type == "BOOLEAN" or (s.type in ("VALUE", "VECTOR") and "scale" in s.name.lower())


def _one(v):
    """True if a plain value is 1 (a vector: every component)."""
    if isinstance(v, tuple):
        return bool(v) and all(abs(x - 1.0) <= TOL for x in v)
    return isinstance(v, (int, float)) and abs(v - 1.0) <= TOL


def _valued(s):
    """True if input s has a value of its own that its node shows (not a Geometry, not a field
    input such as Position)."""
    return hasattr(s, "default_value") and not getattr(s, "hide_value", False)


def _changed(s, ref):
    """True if input s holds a value worth showing. A number or vector: any value but one that
    changes nothing and that its node starts with: a zero, or a scale of 1 (_unit). A zero set
    by hand where a new node has something else stays (the Factor 0 of a Mix, a Scale of
    0, 0, 0). A text: any but the empty one. Another type (a menu, a colour, an object), and
    every type on the Group Output: a value its node does not start with. ref: Defaults.of(node),
    a function, called only when the node's defaults are needed."""
    if not _valued(s):
        return False
    v = _plain(s.default_value)
    plain = s.type in PLAIN and s.node.bl_idname != GROUP_OUTPUT
    if plain and s.type == "STRING":
        return not _zero(v)
    if plain and not _zero(v) and not (_unit(s) and _one(v)):
        return True
    ref = ref()
    if ref is None:
        return not (plain and _zero(v))  # defaults not known: only a zero goes
    if s.identifier not in ref:
        return not _zero(v)
    return not _same(v, ref[s.identifier])


def plan(nt, keep=(), names=None):
    """What a collapse of tree nt would change: [(node name, 'inputs' | 'outputs', index, hide)],
    and (node name, 'options', 0, hide) for the options of a group node. keep: the keep list (see
    patterns); names: only these nodes (default: every node)."""
    pats = patterns(keep)
    out = []
    with Defaults(nt) as defaults:
        for n in nt.nodes:
            if n.bl_idname in SKIP or (names is not None and n.name not in names):
                continue
            if is_group(n) and n.show_options:
                out.append((n.name, "options", 0, True))
            ref = []  # the node's defaults, looked up once and only if a socket needs them

            def default(n=n, ref=ref):
                """Defaults.of(n), kept."""
                if not ref:
                    ref.append(defaults.of(n))
                return ref[0]

            off = switched_off(n)
            for k, s in enumerate(n.inputs):
                if not s.enabled:
                    continue
                show = s.is_linked or _kept(n, s, pats) or (s.identifier not in off and _changed(s, default))
                if s.hide == show:
                    out.append((n.name, "inputs", k, not show))
            if n.bl_idname != GROUP_INPUT and not any(s.is_linked for s in n.outputs):
                continue
            for k, s in enumerate(n.outputs):
                if not s.enabled:
                    continue
                show = s.is_linked or _kept(n, s, pats)
                if s.hide == show:
                    out.append((n.name, "outputs", k, not show))
    return out


def _apply(nt, changes):
    """Set the hide flag of each socket of `changes` (see plan), or show or hide a node's options;
    returns those that took."""
    done = []
    for name, side, k, hide in changes:
        if side == "options":
            nt.nodes[name].show_options = not hide
            done.append((name, side, k, hide))
            continue
        s = getattr(nt.nodes[name], side)[k]
        s.hide = hide
        if s.hide == hide:  # Blender refuses to hide a linked socket
            done.append((name, side, k, hide))
    return done


def collapse(nt, keep=(), names=None):
    """Hide the unused sockets of tree nt (or of the nodes `names`) and show the used ones that
    were hidden. Returns the changes made (see plan)."""
    return _apply(nt, plan(nt, keep, names))


def revert(nt, changes):
    """Undo the changes a collapse returned."""
    _apply(nt, [(name, side, k, not hide) for name, side, k, hide in changes])


def expand(nt, names=None):
    """Show every socket of tree nt (or of the nodes `names`), and the options of its group
    nodes. Returns how many sockets were hidden."""
    shown = 0
    for n in nt.nodes:
        if n.bl_idname in SKIP or (names is not None and n.name not in names):
            continue
        if is_group(n) and not n.show_options:
            n.show_options = True
        for s in list(n.inputs) + list(n.outputs):
            if s.hide:
                s.hide = False
                shown += 1
    return shown


def pending(nt, keep=(), names=None):
    """The names of the nodes a collapse would change, sorted."""
    return sorted({c[0] for c in plan(nt, keep, names)})


def before_sort(nt, cfg, names=None):
    """Collapse tree nt (or its nodes `names`) at the start of a sort, if NF050 is on. Returns
    (start, before): the logic fingerprint as the tree was, and the one the sort must keep. They
    differ only in which sockets are hidden; if anything else differs the collapse is undone and
    RuntimeError raised."""
    from . import check

    start = check.fingerprint(nt)
    if not cfg.on("NF050"):
        return start, start
    changes = collapse(nt, cfg.keep, names)
    if not changes:
        return start, start
    before = check.fingerprint(nt)
    d = check.diff(check.shown(start), check.shown(before))
    if d:
        revert(nt, changes)
        raise RuntimeError(f"collapsing sockets changed the logic: {d[:3]}")
    return start, before
