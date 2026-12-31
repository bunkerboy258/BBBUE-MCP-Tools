COLLECTIONS = {
    "asset.audit": ("assets.inspect_asset_packages", "asset_paths", 64),
    "animation.audit": ("animation.probe_animation_component_poses", "asset_paths", 32),
    "animation.channels": ("skeleton_migration.inspect_sequence_channels", "sequence_paths", 64),
}


def step(tool, fields=(), *, fixed=None, wrap=None, when=None):
    return {"tool": tool, "fields": fields, "fixed": fixed or {}, "wrap": wrap or {}, "when": when}


def preview(tool):
    return [step(tool, "*", fixed={"dry_run": True}), step(tool, "*", when="apply")]


START = step("app.StartPIE", ["options"])
STOP = step("app.StopPIE")
GRAPH = "blueprint.inspect_blueprint_graph"
ROUTINES = {
    "asset.move": [*preview("assets.move_assets_batch")],
    "asset.cleanup": [step("assets.inspect_asset_packages", ["asset_paths"]),
                      *preview("assets.delete_unreferenced_project_assets")],
    "blueprint.inspect": [step(GRAPH, ["graph_path"]), step(GRAPH, ["graph_path", "node_guids", "limit"],
        fixed={"view": "logic", "expected_snapshot": {"$ref":"s0.snapshot"}})],
    "blueprint.edit": [step("blueprint_dsl.read", ["assetPath", "scope"]), step("blueprint_dsl.edit", "*"),
                       step("blueprint_dsl.read", ["assetPath", "scope"])],
    "blueprint.organize": [step("blueprint.edit_blueprint_graph_comments", ["graph_path","request"],
        fixed={"dry_run": False}, when="request"), step("blueprint.format_blueprint_graph", "*"),
        step(GRAPH, ["graph_path"], fixed={"view": "geometry"})],
    "animation.retarget": [*preview("retarget.retarget_sequences"),
        step("skeleton_migration.inspect_sequence_channels", wrap={"sequence_paths":"targets"}, when="apply")],
    "animation.compare": [step("retarget.inspect_animation_poses", "*")],
    "animation.curves": [*preview("editor.replace_animation_float_curve"),
        step("editor.inspect_animation_float_curves", wrap={"asset_paths":"asset_path","curve_names":"curve_name"}, when="apply")],
    "level.inspect": [step("scene_capture_toolset.ListWorlds"), step("external.level.list_level_actors", "*"),
                      step("asset.GetDependencies", ["assetPath"], when="assetPath")],
    "runtime.verify": [START, step("app.IsPIERunning"), step("animation.probe_pie_character_animation_runtime"), STOP],
    "runtime.capture": [START, step("animation.start_pie_character_motion_capture", "*"),
                        step("animation.get_pie_character_motion_capture_status"), STOP],
    "runtime.profile": [START, step("runtime.profile_scene_gpu", fixed={"action":"prepare"}),
                        step("runtime.profile_scene_gpu", fixed={"action":"capture"}),
                        step("runtime.inspect_scene_frame_metrics"), step("runtime.profile_scene_gpu", fixed={"action":"restore"}), STOP],
}


def routines(tools):
    """/** @return 仅为已接入的完整步骤编译参数与执行顺序 */"""
    for name, steps in ROUTINES.items():
        if not all(item["tool"] in tools for item in steps):
            continue
        properties, required, compiled = {}, [], []
        for item in steps:
            schema = tools[item["tool"]]["parameters"]
            keys = item["fields"]
            if keys == "*":
                keys = [key for key in schema["properties"] if key not in item["fixed"]]
            for key in keys:
                properties[key] = schema["properties"][key]
                if key in schema.get("required", []) and not item["when"] and key not in required:
                    required.append(key)
            compiled.append(dict(item, fields=keys))
        if "dry_run" in properties:
            properties["dry_run"] = {"type":"boolean", "default":True}
        if name == "animation.compare":
            properties["asset_paths"] = dict(properties["asset_paths"], minItems=2)
        yield name, {"steps":compiled, "parameters":{"type":"object", "properties":properties,
            "required":required, "additionalProperties":False}}
