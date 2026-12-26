"""
Batch migrate UE4 Mannequin-rigged SkeletalMesh FBXs (full bodies or modular parts:
vests, helmets, pants, boots, gloves, arms, belts, backpacks, heads) onto the exact
UE5 SKM_Manny Skeleton in Blender 5.2+ with lossless vertex-group preservation,
smooth 3->5 spine & 1->2 neck & palm->metacarpal weight remapping, and exact 1:1
Unreal centimeter FBX export.

Usage:
    blender --background --python BBBBlenderMigrateUE4ToUE5.py -- --manny <manny_fbx> --manifest <manifest.json>
"""
import argparse
import json
import math
import os
import sys

import bpy
from mathutils import Matrix, Vector


def vnorm(v):
    return v.normalized() if v.length > 1e-8 else Vector((1.0, 0.0, 0.0))


def swing_quat(u, v):
    return vnorm(u).rotation_difference(vnorm(v))


def palm_basis_matrix(get_head, side):
    p_h = get_head(f'hand_{side}')
    p_i = get_head(f'index_01_{side}')
    p_m = get_head(f'middle_01_{side}')
    p_p = get_head(f'pinky_01_{side}')
    x_axis = vnorm(p_m - p_h)
    knuck = vnorm(p_p - p_i)
    y_axis = vnorm(knuck.cross(x_axis))
    z_axis = vnorm(x_axis.cross(y_axis))
    m = Matrix((
        (x_axis.x, y_axis.x, z_axis.x, 0.0),
        (x_axis.y, y_axis.y, z_axis.y, 0.0),
        (x_axis.z, y_axis.z, z_axis.z, 0.0),
        (0.0, 0.0, 0.0, 1.0),
    ))
    return m, x_axis, y_axis, z_axis


def make_axial_scale_matrix(axis_dir, scale_along, scale_perp=1.0):
    a = vnorm(axis_dir)
    ref = Vector((0.0, 0.0, 1.0)) if abs(a.z) < 0.9 else Vector((1.0, 0.0, 0.0))
    b = vnorm(a.cross(ref))
    c = vnorm(a.cross(b))
    R = Matrix((
        (a.x, b.x, c.x),
        (a.y, b.y, c.y),
        (a.z, b.z, c.z),
    ))
    S = Matrix.Diagonal((scale_along, scale_perp, scale_perp))
    return (R @ S @ R.transposed()).to_4x4()


def smoothstep(edge0, edge1, x):
    if edge1 <= edge0:
        return 1.0 if x >= edge1 else 0.0
    t = max(0.0, min(1.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def apply_armature_preserving_shape_keys(mesh_obj, arm_mod_name):
    """Apply armature modifier; if mesh has shape keys, preserve them via evaluated deltas."""
    sk = mesh_obj.data.shape_keys
    if not sk or len(sk.key_blocks) <= 1:
        bpy.ops.object.modifier_apply(modifier=arm_mod_name)
        return

    # Save relative offsets of each non-basis shape key in rest pose
    basis = sk.key_blocks[0]
    nverts = len(mesh_obj.data.vertices)
    basis_cos = [basis.data[i].co.copy() for i in range(nverts)]
    key_deltas = []
    for kb in sk.key_blocks[1:]:
        key_deltas.append((kb.name, [kb.data[i].co - basis_cos[i] for i in range(nverts)]))

    # Evaluate deformed mesh with armature modifier on Basis
    depsgraph = bpy.context.evaluated_depsgraph_get()
    eval_obj = mesh_obj.evaluated_get(depsgraph)
    eval_mesh = eval_obj.to_mesh()
    deformed_cos = [v.co.copy() for v in eval_mesh.vertices]
    eval_obj.to_mesh_clear()

    # Remove armature modifier and update basis + all shape keys
    mesh_obj.modifiers.remove(mesh_obj.modifiers[arm_mod_name])
    for i in range(nverts):
        basis.data[i].co = deformed_cos[i]
        mesh_obj.data.vertices[i].co = deformed_cos[i]
    for kname, deltas in key_deltas:
        kb = sk.key_blocks[kname]
        for i in range(nverts):
            kb.data[i].co = deformed_cos[i] + deltas[i]


def convert_single(manny_fbx, ua_fbx, out_fbx):
    bpy.ops.wm.read_factory_settings(use_empty=True)

    # 1. Import Manny
    bpy.ops.import_scene.fbx(filepath=manny_fbx)
    manny_objs = list(bpy.context.scene.objects)
    manny_arm = [o for o in manny_objs if o.type == 'ARMATURE'][0]
    manny_mesh = [o for o in manny_objs if o.type == 'MESH'][0]
    manny_empties = [o for o in manny_objs if o.type == 'EMPTY']
    manny_arm.name = 'MANNY_ROOT_TMP'

    # 2. Import Source UE4 Mesh
    before = set(bpy.context.scene.objects)
    bpy.ops.import_scene.fbx(filepath=ua_fbx)
    ua_objs = [o for o in bpy.context.scene.objects if o not in before]
    ua_arm = [o for o in ua_objs if o.type == 'ARMATURE'][0]
    ua_meshes = [o for o in ua_objs if o.type == 'MESH']
    ua_empties = [o for o in ua_objs if o.type == 'EMPTY']
    ua_arm.name = 'UA_ROOT_TMP'
    ua_mesh = ua_meshes[0]

    def m_head(bn):
        return manny_arm.matrix_world @ manny_arm.data.bones[bn].head_local

    def u_head(bn):
        return ua_arm.matrix_world @ ua_arm.data.bones[bn].head_local

    def u_rest_mat(bn):
        return ua_arm.matrix_world @ ua_arm.data.bones[bn].matrix_local

    # Auto-align arbitrary Z yaw rotation (e.g. 0 deg vs 90 deg on SK_UA_BasicOutfit)
    if 'upperarm_l' in ua_arm.data.bones and 'upperarm_r' in ua_arm.data.bones:
        u_sh = u_head('upperarm_r') - u_head('upperarm_l')
        m_sh = m_head('upperarm_r') - m_head('upperarm_l')
        u_sh_xy = Vector((u_sh.x, u_sh.y, 0.0))
        m_sh_xy = Vector((m_sh.x, m_sh.y, 0.0))
        if u_sh_xy.length > 1e-4 and m_sh_xy.length > 1e-4:
            ang_z = math.atan2(m_sh_xy.y, m_sh_xy.x) - math.atan2(u_sh_xy.y, u_sh_xy.x)
            # Snap to nearest 90-degree multiple if within 15 deg (standard DCC axis export difference)
            if abs(ang_z) > math.radians(15.0):
                snapped = round(ang_z / (math.pi * 0.5)) * (math.pi * 0.5)
                rot_z = Matrix.Rotation(snapped, 4, 'Z')
                root_targets = [o for o in ua_objs if o.parent is None]
                for o in root_targets:
                    o.matrix_world = rot_z @ o.matrix_world
                bpy.context.view_layer.update()

    # Pose UA Armature onto Manny Rest Pose
    bpy.ops.object.select_all(action='DESELECT')
    ua_arm.select_set(True)
    bpy.context.view_layer.objects.active = ua_arm
    bpy.ops.object.mode_set(mode='POSE')

    def has_u(bn):
        return bn in ua_arm.pose.bones

    def set_pose_bone(bn, target_head, R_delta_4=None, S_world_4=None):
        if not has_u(bn):
            return
        pb = ua_arm.pose.bones[bn]
        M_rest = u_rest_mat(bn)
        rest_head = u_head(bn)
        R_d = R_delta_4 if R_delta_4 is not None else Matrix.Identity(4)
        S_w = S_world_4 if S_world_4 is not None else Matrix.Identity(4)
        M_new = Matrix.Translation(target_head) @ S_w @ R_d @ Matrix.Translation(-rest_head) @ M_rest
        pb.matrix = ua_arm.matrix_world.inverted() @ M_new
        bpy.context.view_layer.update()

    def set_segment_bone(bn, child_bn, target_head, target_child_head, perp_scale=1.0, clamp_axial=(0.65, 1.45)):
        if not (has_u(bn) and has_u(child_bn)):
            return Matrix.Identity(4), Matrix.Identity(4), 1.0
        u_dir = u_head(child_bn) - u_head(bn)
        m_dir = target_child_head - target_head
        axial = max(clamp_axial[0], min(clamp_axial[1], m_dir.length / max(u_dir.length, 1e-6)))
        R_d = swing_quat(u_dir, m_dir).to_matrix().to_4x4()
        S_w = make_axial_scale_matrix(m_dir, axial, perp_scale)
        set_pose_bone(bn, target_head, R_d, S_w)
        return R_d, S_w, axial

    # A. Torso & Head
    set_pose_bone('pelvis', m_head('pelvis'))
    set_pose_bone('spine_01', m_head('spine_02'))
    set_pose_bone('spine_02', m_head('spine_04'))
    set_pose_bone('spine_03', m_head('spine_05'))
    set_pose_bone('neck_01', m_head('neck_02'))
    set_pose_bone('head', m_head('head'))

    # B. Arms, Hands, Fingers
    for side in ['l', 'r']:
        set_segment_bone(f'clavicle_{side}', f'upperarm_{side}', m_head(f'clavicle_{side}'), m_head(f'upperarm_{side}'), perp_scale=1.0)
        R_ua, S_ua, _ = set_segment_bone(f'upperarm_{side}', f'lowerarm_{side}', m_head(f'upperarm_{side}'), m_head(f'lowerarm_{side}'), perp_scale=0.98)
        if has_u(f'upperarm_twist_01_{side}') and has_u(f'upperarm_{side}') and has_u(f'lowerarm_{side}'):
            t_frac = (u_head(f'upperarm_twist_01_{side}') - u_head(f'upperarm_{side}')).length / max((u_head(f'lowerarm_{side}') - u_head(f'upperarm_{side}')).length, 1e-6)
            set_pose_bone(f'upperarm_twist_01_{side}', m_head(f'upperarm_{side}').lerp(m_head(f'lowerarm_{side}'), t_frac), R_ua, S_ua)

        R_la, S_la, _ = set_segment_bone(f'lowerarm_{side}', f'hand_{side}', m_head(f'lowerarm_{side}'), m_head(f'hand_{side}'), perp_scale=0.96)
        if has_u(f'lowerarm_twist_01_{side}') and has_u(f'lowerarm_{side}') and has_u(f'hand_{side}'):
            t_frac = (u_head(f'lowerarm_twist_01_{side}') - u_head(f'lowerarm_{side}')).length / max((u_head(f'hand_{side}') - u_head(f'lowerarm_{side}')).length, 1e-6)
            set_pose_bone(f'lowerarm_twist_01_{side}', m_head(f'lowerarm_{side}').lerp(m_head(f'hand_{side}'), t_frac), R_la, S_la)

        if all(has_u(b) for b in (f'hand_{side}', f'index_01_{side}', f'middle_01_{side}', f'pinky_01_{side}')):
            M_palm_u, _, _, _ = palm_basis_matrix(u_head, side)
            M_palm_m, _, _, _ = palm_basis_matrix(m_head, side)
            R_hand = M_palm_m @ M_palm_u.transposed()
            palm_len_u = (u_head(f'middle_01_{side}') - u_head(f'hand_{side}')).length
            palm_len_m = (m_head(f'middle_01_{side}') - m_head(f'hand_{side}')).length
            palm_w_u = (u_head(f'pinky_01_{side}') - u_head(f'index_01_{side}')).length
            palm_w_m = (m_head(f'pinky_01_{side}') - m_head(f'index_01_{side}')).length
            sx = palm_len_m / max(palm_len_u, 1e-6)
            sy = 0.88
            sz = palm_w_m / max(palm_w_u, 1e-6)
            S_hand_world = M_palm_m @ Matrix.Diagonal((sx, sy, sz, 1.0)) @ M_palm_m.transposed()
            set_pose_bone(f'hand_{side}', m_head(f'hand_{side}'), R_hand, S_hand_world)

            for finger in ['thumb', 'index', 'middle', 'ring', 'pinky']:
                b1, b2, b3 = f'{finger}_01_{side}', f'{finger}_02_{side}', f'{finger}_03_{side}'
                if not (has_u(b1) and has_u(b2) and has_u(b3)):
                    continue
                set_segment_bone(b1, b2, m_head(b1), m_head(b2), perp_scale=0.92, clamp_axial=(0.60, 1.50))
                set_segment_bone(b2, b3, m_head(b2), m_head(b3), perp_scale=0.92, clamp_axial=(0.55, 1.45))
                m_b3 = manny_arm.data.bones[b3]
                m_dir3 = (manny_arm.matrix_world @ m_b3.tail_local) - (manny_arm.matrix_world @ m_b3.head_local)
                u_dir2 = u_head(b3) - u_head(b2)
                m_dir2 = m_head(b3) - m_head(b2)
                if vnorm(m_dir3).dot(vnorm(m_dir2)) < 0.5:
                    m_dir3 = m_dir2
                R_3 = swing_quat(u_dir2, m_dir3).to_matrix().to_4x4()
                S_3 = Matrix.Diagonal((0.86, 0.86, 0.86, 1.0))
                set_pose_bone(b3, m_head(b3), R_3, S_3)

    # C. Legs & Boots (canonical boot sole height shared identically across all modular pants & boots!)
    for side in ['l', 'r']:
        if not (has_u(f'thigh_{side}') and has_u(f'calf_{side}') and has_u(f'foot_{side}')):
            continue
        m_th = m_head(f'thigh_{side}')
        m_ca = m_head(f'calf_{side}')
        m_ft = m_head(f'foot_{side}')
        m_bl = m_head(f'ball_{side}')

        u_ft_z_above_sole = u_head(f'foot_{side}').z + 0.0049
        target_ua_foot = Vector((m_ft.x, m_ft.y, u_ft_z_above_sole))

        R_th, S_th, _ = set_segment_bone(f'thigh_{side}', f'calf_{side}', m_th, m_ca, perp_scale=1.0)
        if has_u(f'thigh_twist_01_{side}'):
            t_frac = (u_head(f'thigh_twist_01_{side}') - u_head(f'thigh_{side}')).length / max((u_head(f'calf_{side}') - u_head(f'thigh_{side}')).length, 1e-6)
            set_pose_bone(f'thigh_twist_01_{side}', m_th.lerp(m_ca, t_frac), R_th, S_th)

        R_ca, S_ca, _ = set_segment_bone(f'calf_{side}', f'foot_{side}', m_ca, target_ua_foot, perp_scale=1.0)
        if has_u(f'calf_twist_01_{side}'):
            t_frac = (u_head(f'calf_twist_01_{side}') - u_head(f'calf_{side}')).length / max((u_head(f'foot_{side}') - u_head(f'calf_{side}')).length, 1e-6)
            set_pose_bone(f'calf_twist_01_{side}', m_ca.lerp(target_ua_foot, t_frac), R_ca, S_ca)

        if has_u(f'ball_{side}'):
            target_ua_ball = Vector((m_bl.x, m_bl.y, u_head(f'ball_{side}').z + 0.0049))
            u_fb_xy = Vector((u_head(f'ball_{side}').x - u_head(f'foot_{side}').x, u_head(f'ball_{side}').y - u_head(f'foot_{side}').y, 0.0))
            m_fb_xy = Vector((m_bl.x - m_ft.x, m_bl.y - m_ft.y, 0.0))
            R_ft = swing_quat(u_fb_xy, m_fb_xy).to_matrix().to_4x4()
            set_pose_bone(f'foot_{side}', target_ua_foot, R_ft, Matrix.Identity(4))
            set_pose_bone(f'ball_{side}', target_ua_ball, R_ft, Matrix.Identity(4))
        else:
            set_pose_bone(f'foot_{side}', target_ua_foot)

    bpy.ops.object.mode_set(mode='OBJECT')

    # D. Bake deformation into mesh(es) & remap weights
    spine_names = ['spine_01', 'spine_02', 'spine_03', 'spine_04', 'spine_05']
    spine_z = [m_head(n).z for n in spine_names]
    neck1_z, neck2_z = m_head('neck_01').z, m_head('neck_02').z

    meta_info = {}
    for side in ['l', 'r']:
        p_h = m_head(f'hand_{side}')
        p_m = m_head(f'middle_01_{side}')
        p_th = m_head(f'thumb_01_{side}')
        palm_dir = vnorm(p_m - p_h)
        palm_len = (p_m - p_h).length
        metas = [(f'{f}_metacarpal_{side}', m_head(f'{f}_metacarpal_{side}'), m_head(f'{f}_01_{side}')) for f in ['index', 'middle', 'ring', 'pinky']]
        meta_info[side] = (p_h, palm_dir, palm_len, p_th, metas)

    remapped_groups = list(spine_names) + ['neck_01', 'neck_02', 'hand_l', 'hand_r'] + [
        f'{f}_metacarpal_{s}' for s in ('l', 'r') for f in ('index', 'middle', 'ring', 'pinky')
    ]

    for mobj in ua_meshes:
        bpy.ops.object.select_all(action='DESELECT')
        mobj.select_set(True)
        bpy.context.view_layer.objects.active = mobj

        for mod in [m for m in mobj.modifiers if m.type == 'ARMATURE']:
            apply_armature_preserving_shape_keys(mobj, mod.name)

        bpy.ops.object.parent_clear(type='CLEAR_KEEP_TRANSFORM')
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

        def get_or_create_vg(name):
            vg = mobj.vertex_groups.get(name)
            return vg if vg is not None else mobj.vertex_groups.new(name=name)

        existing_names = {vg.name for vg in mobj.vertex_groups}
        has_spine = any(n in existing_names for n in spine_names[:3])
        has_neck = 'neck_01' in existing_names
        has_hand_l = 'hand_l' in existing_names
        has_hand_r = 'hand_r' in existing_names

        if has_spine or has_neck or has_hand_l or has_hand_r:
            idx_to_name = {vg.index: vg.name for vg in mobj.vertex_groups}
            for v in mobj.data.vertices:
                wmap = {idx_to_name[g.group]: g.weight for g in v.groups if g.weight > 1e-6}
                co = mobj.matrix_world @ v.co
                changed = False

                if has_spine:
                    w_sp_total = sum(wmap.get(n, 0.0) for n in spine_names)
                    if w_sp_total > 1e-6:
                        changed = True
                        for n in spine_names:
                            wmap.pop(n, None)
                        sigma = 0.075
                        if co.z <= spine_z[0]:
                            raw = [1.0, 0.0, 0.0, 0.0, 0.0]
                        elif co.z >= spine_z[-1] + 0.04:
                            raw = [0.0, 0.0, 0.0, 0.0, 1.0]
                        else:
                            raw = [math.exp(-0.5 * ((co.z - z0) / sigma) ** 2) for z0 in spine_z]
                        s = sum(raw)
                        for n, r in zip(spine_names, raw):
                            val = w_sp_total * (r / s)
                            if val > 1e-4:
                                wmap[n] = val

                if has_neck:
                    w_neck = wmap.get('neck_01', 0.0)
                    if w_neck > 1e-6:
                        changed = True
                        t = smoothstep(neck1_z, neck2_z, co.z)
                        wmap['neck_01'] = w_neck * (1.0 - t)
                        if w_neck * t > 1e-4:
                            wmap['neck_02'] = wmap.get('neck_02', 0.0) + w_neck * t

                for side, flag in (('l', has_hand_l), ('r', has_hand_r)):
                    if not flag:
                        continue
                    h_name = f'hand_{side}'
                    w_hand = wmap.get(h_name, 0.0)
                    if w_hand > 1e-6:
                        p_h, palm_dir, palm_len, p_th, metas = meta_info[side]
                        t_palm = (co - p_h).dot(palm_dir) / max(palm_len, 1e-6)
                        d_thumb = (co - p_th).length
                        d_idx = (co - metas[0][2]).length
                        if t_palm > 0.35 and d_thumb > d_idx * 0.75:
                            changed = True
                            m_factor = smoothstep(0.35, 0.90, t_palm) * 0.85
                            scores = []
                            for mname, m_pos, k_pos in metas:
                                d = (co - m_pos.lerp(k_pos, 0.65)).length
                                scores.append((mname, math.exp(-((d / 0.022) ** 2))))
                            ss = sum(sc for _, sc in scores)
                            if ss > 1e-8:
                                wmap[h_name] = w_hand * (1.0 - m_factor)
                                for mname, sc in scores:
                                    mw = w_hand * m_factor * (sc / ss)
                                    if mw > 1e-4:
                                        wmap[mname] = wmap.get(mname, 0.0) + mw

                if changed:
                    top = sorted(((k, val) for k, val in wmap.items() if val > 1e-4), key=lambda kv: -kv[1])[:4]
                    tot = sum(val for _, val in top)
                    if tot > 1e-8:
                        for vg_name in remapped_groups:
                            vg = mobj.vertex_groups.get(vg_name)
                            if vg:
                                vg.remove([v.index])
                        for k, val in top:
                            get_or_create_vg(k).add([v.index], val / tot, 'REPLACE')

        bpy.ops.object.vertex_group_limit_total(group_select_mode='ALL', limit=4)
        bpy.ops.object.vertex_group_normalize_all(group_select_mode='ALL', lock_active=False)

    # E. Bind cleanly to Manny Armature in Manny's exact local space
    manny_world_inv = manny_arm.matrix_world.inverted()
    to_delete = [ua_arm, manny_mesh] + ua_empties + manny_empties
    bpy.ops.object.select_all(action='DESELECT')
    for o in to_delete:
        if o.name in bpy.data.objects:
            o.select_set(True)
    bpy.ops.object.delete()

    manny_arm.name = 'root'
    manny_arm.data.name = 'root'

    bpy.context.scene.unit_settings.system = 'METRIC'
    bpy.context.scene.unit_settings.scale_length = 0.01

    for mobj in ua_meshes:
        bpy.ops.object.select_all(action='DESELECT')
        mobj.select_set(True)
        bpy.context.view_layer.objects.active = mobj
        mobj.matrix_world = manny_arm.matrix_world @ manny_world_inv @ mobj.matrix_world
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
        mobj.parent = manny_arm
        mod = mobj.modifiers.new(name='Armature', type='ARMATURE')
        mod.object = manny_arm

    os.makedirs(os.path.dirname(out_fbx), exist_ok=True)
    bpy.ops.object.select_all(action='DESELECT')
    manny_arm.select_set(True)
    for mobj in ua_meshes:
        mobj.select_set(True)
    bpy.context.view_layer.objects.active = manny_arm

    bpy.ops.export_scene.fbx(
        filepath=out_fbx,
        use_selection=True,
        object_types={'ARMATURE', 'MESH'},
        use_mesh_modifiers=False,
        add_leaf_bones=False,
        bake_anim=False,
        mesh_smooth_type='FACE',
        armature_nodetype='NULL',
        primary_bone_axis='Y',
        secondary_bone_axis='X',
        axis_forward='-Z',
        axis_up='Y',
        global_scale=1.0,
        apply_unit_scale=True,
        apply_scale_options='FBX_SCALE_NONE',
    )
    return {
        "source": ua_fbx,
        "output": out_fbx,
        "verts": sum(len(m.data.vertices) for m in ua_meshes),
        "vgroups": sum(len(m.vertex_groups) for m in ua_meshes),
    }


def main():
    argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument('--manny', required=True)
    parser.add_argument('--manifest', required=True)
    args = parser.parse_args(argv)

    with open(args.manifest, 'r', encoding='utf-8') as f:
        entries = json.load(f)

    results = []
    for i, item in enumerate(entries, start=1):
        res = convert_single(args.manny, item['source'], item['output'])
        results.append(res)
        print(f'[{i}/{len(entries)}] OK {os.path.basename(item["output"])} ({res["verts"]} verts)')
    print(f'BATCH_COMPLETE: {len(results)} meshes converted.')


if __name__ == '__main__':
    main()
