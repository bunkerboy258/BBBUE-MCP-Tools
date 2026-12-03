import json

import unreal

from BBBAssetWritePolicy import require_asset_write


def configure_pbr_neutral_tonemapper(material_path: str) -> str:
    """/** @param material_path 自有色调映射材质包 @return 替换色调映射的材质保存与回读结果 */"""
    if not material_path.startswith("/Game/_Project/"):
        raise ValueError("色调映射只允许自有材质包")

    exists = unreal.EditorAssetLibrary.does_asset_exist(material_path)
    require_asset_write([material_path] if exists else [], destinations=[] if exists else [material_path])
    domain = unreal.MaterialDomain.MD_POST_PROCESS
    location = unreal.BlendableLocation.BL_REPLACING_TONEMAPPER
    if exists:
        material = unreal.EditorAssetLibrary.load_asset(material_path)
        if (not isinstance(material, unreal.Material) or material.get_editor_property("material_domain") != domain
                or material.get_editor_property("blendable_location") != location):
            raise ValueError("只能更新替换色调映射的后处理材质")
    else:
        directory, name = material_path.rsplit("/", 1)
        assets = unreal.AssetToolsHelpers.get_asset_tools()
        material = assets.create_asset(name, directory, unreal.Material, unreal.MaterialFactoryNew())
        if not material:
            raise RuntimeError("创建色调映射材质失败")
        material.set_editor_property("material_domain", domain)
        material.set_editor_property("blendable_location", location)

    editing = unreal.MaterialEditingLibrary
    editing.delete_all_material_expressions(material)
    shader = editing.create_material_expression(material, unreal.MaterialExpressionCustom, 0, 0)
    shader.set_editor_property("description", "Khronos PBR Neutral 到 SDR sRGB")
    shader.set_editor_property("output_type", unreal.CustomMaterialOutputType.CMOT_FLOAT3)
    inputs = []
    for name in ("Scene", "Bloom", "SceneGain"):
        entry = unreal.CustomInput()
        entry.set_editor_property("input_name", name)
        inputs.append(entry)
    shader.set_editor_property("inputs", inputs)
    shader.set_editor_property("code", """
float3 color = max(0.0, (Scene.rgb + Bloom.rgb) * SceneGain);
float minimum = min(color.r, min(color.g, color.b));
float offset = minimum < 0.08 ? minimum * (1.0 - 6.25 * minimum) : 0.04;
color -= offset;

float peak = max(color.r, max(color.g, color.b));
if (peak > 0.76)
{
    float compressed = 1.0 - (0.24 * 0.24) / (peak + 0.24 - 0.76);
    float saturation = rcp(1.0 + 0.15 * (peak - compressed));
    color = lerp(compressed.xxx, color * (compressed / peak), saturation);
}

return lerp(12.92 * color, 1.055 * pow(max(color, 0.000001), 1.0 / 2.4) - 0.055, step(0.0031308, color));
""")

    for index, (name, texture_id) in enumerate((
            ("Scene", unreal.SceneTextureId.PPI_POST_PROCESS_INPUT0),
            ("Bloom", unreal.SceneTextureId.PPI_POST_PROCESS_INPUT2))):
        node = editing.create_material_expression(material, unreal.MaterialExpressionSceneTexture, -440, index * 230)
        node.set_editor_property("scene_texture_id", texture_id)
        if not editing.connect_material_expressions(node, "Color", shader, name):
            raise RuntimeError("色调映射场景输入连接失败 " + name)
    gain = editing.create_material_expression(material, unreal.MaterialExpressionScalarParameter, -440, 460)
    gain.set_editor_property("parameter_name", "SceneExposureGain")
    gain.set_editor_property("default_value", 1.0)
    if not editing.connect_material_expressions(gain, "", shader, "SceneGain"):
        raise RuntimeError("色调映射场景曝光校准连接失败")
    if not editing.connect_material_property(shader, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR):
        raise RuntimeError("色调映射输出连接失败")
    editing.recompile_material(material)
    if not unreal.EditorAssetLibrary.save_loaded_asset(material, False):
        raise RuntimeError("色调映射材质保存失败")

    saved = unreal.EditorAssetLibrary.load_asset(material_path)
    count = editing.get_num_material_expressions(saved)
    saved_gain = editing.get_material_default_scalar_parameter_value(saved, "SceneExposureGain")
    if (saved.get_editor_property("material_domain") != domain or saved.get_editor_property("blendable_location") != location
            or count != 4 or saved_gain != 1.0):
        raise RuntimeError("色调映射材质回读不一致")
    return json.dumps({"material": saved.get_path_name(), "saved": True, "expressions": count,
                       "operator": "Khronos PBR Neutral", "output": "SDR sRGB"}, ensure_ascii=False)
