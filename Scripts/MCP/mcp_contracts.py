import copy
import hashlib
import json
from pathlib import Path
import ast
from functools import lru_cache
from MCP.mcp_result import object_path
from MCP.mcp_response import resolve_schema


INPUT_SHAPES = {
    'Vector3': {'type': 'array', 'items': {'type': 'number'}, 'minItems': 3, 'maxItems': 3},
    'Names': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 0},
    'Properties': {'type': 'object', 'additionalProperties': True},
    'StringMap': {'type': 'object', 'additionalProperties': {'type': 'string'}},
    'TransformEuler': {
        'type': 'object',
        'properties': {
            'location': {'type': 'array', 'items': {'type': 'number'}, 'minItems': 3, 'maxItems': 3},
            'rotation': {'type': 'array', 'items': {'type': 'number'}, 'minItems': 3, 'maxItems': 3},
            'scale': {'type': 'array', 'items': {'type': 'number'}, 'minItems': 3, 'maxItems': 3},
        },
        'required': ['location', 'rotation'],
        'additionalProperties': False,
    },
    'TransformQuaternion': {
        'type': 'object',
        'properties': {
            'position': {'type': 'array', 'items': {'type': 'number'}, 'minItems': 3, 'maxItems': 3},
            'rotation': {'type': 'array', 'items': {'type': 'number'}, 'minItems': 4, 'maxItems': 4},
            'scale': {'type': 'array', 'items': {'type': 'number'}, 'minItems': 3, 'maxItems': 3},
        },
        'required': [],
        'additionalProperties': False,
    },
}


TOOL_POLICIES = {
    "cinematic.record_player_take": {"access":"pie", "world":"any", "scope":{"kind":"session"}},
    "cinematic.create_media_ui_material": {"access":"write", "world":"editor", "scope":{"fields":["asset_path"]}},
    "cinematic.create_shot": {"access":"write", "world":"editor", "scope":{"fields":["asset_path"]}},
    "cinematic.render_shot": {"access":"write", "world":"editor", "scope":{"fields":["asset_path"]}},
    "cinematic.configure_take_camera": {"access":"write", "world":"editor", "scope":{"fields":["sequence_path"]}},
    "cinematic.inspect_render": {"access":"read", "world":"any", "scope":{}},
    "cinematic.inspect_take_actor": {"access":"read", "world":"any", "scope":{}},
    "cinematic.snapshot_pie_appearance": {"access":"read", "world":"pie"},
    'editor.prune_unused_material_expressions': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['material_path']}, 'completion': 'verified_save'},
    'monster_gore.import_special_infected_gore': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['definition_path']}, 'completion': 'verified_save'},
    'external.game.set_game_mode': {'scope': {'kind': 'world'}},
    'external.retarget.initialize_retarget_ops': {'scope': {'fields': ['retargeter_path']}},
    'external.retarget.set_retarget_chain_bones': {'scope': {'fields': ['ik_rig_path']}},
    'external.retarget.set_retargeter_source_ik_rig': {'scope': {'fields': ['retargeter_path']}},
    'external.vision.capture_actors': {'scope': {'kind': 'session'}},
    'external.vision.capture_from': {'scope': {'kind': 'session'}},
    'external.vision.capture_viewport': {'scope': {'kind': 'session'}},
    'editor.create_metasound_preset': {'scope': {'fields': ['asset_path']}, 'world': 'editor', 'completion': 'verified_save'},
    'blueprint.add_enum_function_param': {'scope': {'fields': ['graph_path']}, 'world': 'editor', 'completion': 'verified_save'},
    'blueprint.add_enum_object_map_variable': {'scope': {'fields': ['blueprint_path']}, 'world': 'editor', 'completion': 'verified_save'},
    'animation.assign_notify_instance_tracks': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['asset_path']}, 'completion': 'verified_save'},
    'actor.add_component': {'scope': {'fields': ['owner']}},
    'assets.import_external_packages': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['destination_root']}, 'completion': 'verified_save'},
    'blueprint.convert_notify_blueprint_to_state': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['blueprint_path', 'child_paths']}, 'completion': 'verified_save'},
    'animation.inspect_reference_notify_events': {'access': 'read', 'world': 'editor', 'completion': 'observed'},
    'animation.prepare_kimodo_generation_batch': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['sequence_paths', 'output_asset_paths']}, 'completion': 'observed'},
    'animation.inspect_kimodo_generation_batch': {'access': 'read', 'world': 'any', 'completion': 'observed'},
    'animation.open_kimodo_generation_sequence': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'animation.replace_notify_tracks': {'access': 'write', 'world': 'editor', 'scope': {'rows': ['requests', 'asset_path']}, 'completion': 'verified_save'},
    'preview.capture_slime_presentation': {'access': 'pie', 'world': 'pie', 'scope': {'kind': 'session'}, 'completion': 'activity'},
    'preview.get_slime_capture_status': {'access': 'read', 'world': 'any', 'completion': 'observed'},
    'p_c_g_toolset.CreateGraph': {'scope': {'join': ['path', 'name']}},
    'p_c_g_toolset.SpawnGraphInstance': {'scope': {'kind': 'world'}, 'world': 'editor'},
    'level.trace_surfaces': {'access': 'read', 'world': 'any', 'scope': {'fields': ['expected_level']}, 'completion': 'observed'},
    'level.reuse_authored_lighting': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['expected_level']}, 'completion': 'verified_save'},
    'level.inspect_static_lighting': {'access': 'read', 'world': 'editor', 'scope': {'fields': ['expected_level']}, 'completion': 'observed'},
    'level.prepare_gpu_lightmass_scene': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['expected_level']}, 'completion': 'verified_save'},
    'level.inspect_gpu_lightmass': {'access': 'read', 'world': 'editor', 'scope': {'fields': ['expected_level']}, 'completion': 'observed'},
    'level.build_gpu_lightmass': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['expected_level', 'build_data_path']}, 'completion': 'activity'},
    'level.build_static_lighting': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['expected_level', 'build_data_path']}, 'completion': 'activity'},
    'level.inspect_level_build': {'access': 'read', 'world': 'editor', 'scope': {'fields': ['expected_level']}, 'completion': 'observed'},
    'level.edit_tunnel_visibility': {'world': 'editor', 'scope': {'fields': ['expected_level']}},
    'level.restore_foliage_instances': {'world': 'editor', 'scope': {'fields': ['expected_level']}},
    'level.build_hlod_cluster': {'world': 'editor', 'scope': {'fields': ['expected_level']}},
    'level.rebuild_existing_hlod': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['expected_level']}, 'completion': 'verified_save'},
    'level.build_texture_streaming_data': {'world': 'editor', 'scope': {'fields': ['expected_level']}},
    'level.build_reflection_captures': {'world': 'editor', 'scope': {'fields': ['expected_level', 'build_data_path']}},
    'monster_director.configure_layout': {'scope': {'fields': ['expected_level']}, 'world': 'editor'},
    'monster_director.inspect_directors': {'access': 'read', 'world': 'editor'},
    'monster_director.preview_spawn': {'access': 'read', 'world': 'editor'},
    'level.refresh_navigation_bounds': {'scope': {'fields': ['expected_level']}, 'world': 'editor'},
    'level.inspect_navigation_route': {'access': 'read', 'world': 'editor', 'scope': {'fields': ['expected_level']}, 'completion': 'observed'},
    'level.set_review_view': {'scope': {'fields': ['expected_level']}, 'world': 'editor'},
    'level.load_world_partition_actors': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['expected_level']}, 'completion': 'observed'},
    'monster_traversal.bake_mantle': {'scope': {'fields': ['sequence_path', 'montage_path']}, 'world': 'editor'},
    'monster_traversal.configure_assets': {'scope': {'fields': ['logic_paths', 'presentation_paths', 'blueprint_paths', 'mantle_path', 'climb_path']}, 'world': 'editor'},
    'monster_traversal.build_links': {'scope': {'fields': ['expected_level']}, 'world': 'editor'},
    'monster_traversal.inspect_links': {'access': 'read', 'world': 'editor'},
    'editor.configure_preview_attachments': {'scope': {'fields': ['asset_path']}, 'world': 'editor', 'completion': 'verified_save'},
    'animation_graph.configure_native_weapon_presentation': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['main_path', 'base_path', 'layer_paths']}, 'completion': 'verified_save'},
    'animation_graph.simplify_animation_fact_adapter': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['blueprint_path']}, 'completion': 'verified_save'},
    'preview.probe_mass_behavior': {'access': 'read', 'world': 'pie', 'scope': {'kind': 'session'}},
    'animation_graph.configure_upper_body_pose': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['interface_path', 'base_path', 'main_path', 'layer_paths']}, 'completion': 'verified_save'},
    'animation_graph.configure_snapshot_montage_source': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['blueprint_path']}, 'completion': 'verified_save'},
    'animation_graph.restore_animation_bone_tracks': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['animation_path']}, 'completion': 'verified_save'},
    'animation_graph.rebuild_weapon_aim_additive': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['asset_path', 'reference_path']}, 'completion': 'verified_save'},
    'animation_graph.restore_saved_grip_pose': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['weapon_root']}, 'completion': 'verified_save'},
    'animation_graph.create_weapon_aim_additive': {'scope': {'fields': ['asset_path', 'reference_path']}},
    'motion_matching.configure_in_place_root_velocities': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['asset_paths']}, 'completion': 'verified_save'},
    'motion_matching.inspect_configuration': {'access': 'read', 'world': 'editor', 'completion': 'observed'},
    'motion_matching.migrate_configuration': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['target_paths']}, 'completion': 'verified_save'},
    'editor.configure_animation_root_motion_matrix': {'scope': {'fields': ['asset_paths']}},
    'motion_matching.start_runtime_probe': {'access': 'read', 'world': 'any', 'completion': 'observed'},
    'motion_matching.inspect_runtime_probe': {'access': 'read', 'world': 'any', 'completion': 'observed'},
    'motion_matching.inspect_search_trace': {'access': 'read', 'world': 'any', 'completion': 'observed'},
    'motion_matching.capture_search_timing': {'access': 'read', 'world': 'any', 'completion': 'observed'},
    'motion_matching.stop_runtime_probe': {'access': 'read', 'world': 'any', 'completion': 'observed'},
    'motion_matching.analyze_runtime_probe': {'access': 'read', 'world': 'any', 'completion': 'observed'},
    'motion_matching.prepare_reference_runtime': {'access': 'read', 'world': 'editor', 'completion': 'observed'},
    'motion_matching.start_reference_replay': {'access': 'write', 'world': 'any', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'motion_matching.inspect_reference_replay': {'access': 'read', 'world': 'any', 'completion': 'observed'},
    'motion_matching.stop_reference_replay': {'access': 'write', 'world': 'any', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'motion_matching.create_schema': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['asset_path']}, 'completion': 'verified_save'},
    'motion_matching.configure_bone_channels': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['asset_path']}, 'completion': 'verified_save'},
    'motion_matching.create_database': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['asset_path']}, 'completion': 'verified_save'},
    'motion_matching.inspect_database': {'access': 'read', 'world': 'any', 'completion': 'observed'},
    'motion_matching.configure_database_provider': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['base_path', 'layer_path']}, 'completion': 'verified_save'},
    'motion_matching.configure_main_updates': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['main_path']}, 'completion': 'verified_save'},
    'motion_matching.inspect_animation_blueprints': {'access': 'read', 'world': 'any', 'completion': 'observed'},
    'motion_matching.cleanup_animation_blueprints': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['blueprint_paths']}, 'completion': 'verified_save'},
    'motion_matching.configure_character_montage_graph': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['main_path']}, 'completion': 'verified_save'},
    'motion_matching.collapse_animation_states': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['blueprint_path']}, 'completion': 'verified_save'},
    'motion_matching.replace_motion_matching_pose': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['graph_path']}, 'completion': 'verified_save'},
    'blueprint.configure_transient_pose_watches': {'scope': {'fields': ['blueprint_path']}},
    'blueprint.guard_normalized_vector_output': {'scope': {'fields': ['graph_path']}},
    'blueprint.copy_reference_graph_nodes': {'scope': {'fields': ['target_asset']}},
    'blueprint.extract_update_function': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['graph_path']}, 'completion': 'verified_save'},
    'blueprint.set_blueprint_comment_text': {'scope': {'fields': ['graph_path']}},
    'monster_gore.inspect_monster_presentation': {'access': 'read', 'world': 'any'},
    'monster_gore.import_monster_hit_profile': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['definition_path']}, 'completion': 'verified_save'},
    'monster_gore.save_monster_presentation': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['definition_path']}, 'completion': 'verified_save'},
    'editor.process_animation_fingers': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['asset_paths']}, 'completion': 'verified_save'},
    'monster_gore.configure_monster_wound_materials': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['definition_path']}, 'completion': 'verified_save'},
    'monster_gore.inspect_monster_gore_assets': {'access': 'read', 'world': 'any'},
    'animation_graph.create_aim_offset_from_template': {'scope': {'fields': ['asset_path']}},
    'animation_graph.create_aim_offset_9way': {'scope': {'fields': ['asset_path']}},
    'animation_graph.configure_aim_offset_layer': {'scope': {'fields': ['blueprint_path']}},
    'animation_graph.override_aim_offset_layer': {'scope': {'fields': ['blueprint_path']}},
    'animation_finish.configure_speed_blend': {'scope': {'fields': ['asset_path']}},
    'animation_finish.bake_pose_transition': {'scope': {'fields': ['asset_path']}},
    'animation_finish.bake_traversal_action': {'scope': {'fields': ['sequence_path', 'montage_path']}},
    'animation_finish.configure_fact_animation_finish': {'scope': {'fields': ['asset_path']}},
    'animation_finish.start_pie_fact_motion_capture': {'world': 'pie', 'completion': 'activity'},
    'animation_finish.inspect_pie_fact_motion_capture': {'access': 'read'},
    'control_rig.sample_post_process_rig': {'access': 'read', 'world': 'editor', 'completion': 'observed'},
    'control_rig.create_twist_driver': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['asset_path']}, 'completion': 'verified_save'},
    'control_rig.audit_twist_driver': {'access': 'read', 'world': 'editor', 'completion': 'observed'},
    'control_rig.insert_post_process_rig': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['main_path']}, 'completion': 'verified_save'},
    'grip.author_weapon': {'scope': {'fields': ['weapon_root']}, 'world': 'editor'},
    'grip.apply_action_recipe': {'scope': {'fields': ['weapon_root']}, 'world': 'editor', 'completion': 'verified_save'},
    'grip.sample_static_attachment_surface': {'access': 'read'},
    'editor.sample_skeletal_mesh_surface': {'access': 'read'},
    'editor.audit_hand_pose_layer': {'access': 'read', 'world': 'editor'},
    'editor.configure_hand_pose_layer': {'scope': {'fields': ['main_path', 'base_path', 'interface_path', 'child_layer_paths']}, 'completion': 'verified_save'},
    'editor.configure_right_hand_grip_rotation': {'scope': {'fields': ['base_path', 'child_layer_paths', 'main_path']}, 'completion': 'verified_save'},
    'editor.sample_hand_handling_surface': {'access': 'read'},
    'editor.apply_skeletal_mesh_weights': {'scope': {'fields': ['mesh_path']}, 'world': 'editor', 'completion': 'verified_save'},
    'editor.reparent_skeletal_mesh_socket': {'scope': {'fields': ['mesh_path']}, 'world': 'editor', 'completion': 'verified_save'},
    'editor.set_pie_player_view': {'world': 'pie'},
    'assets.restore_missing_animation_notify_classes': {'scope': {'fields': ['asset_paths']}},
    'editor.spawn_pie_niagara_instances': {'access': 'pie', 'world': 'pie', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'editor.configure_data_asset': {'scope': {'fields': ['asset_path']}, 'completion': 'verified_save'},
    'editor.refresh_montage_links': {'scope': {'fields': ['asset_path']}, 'completion': 'verified_save'},
    'editor.configure_asset_properties': {'scope': {'fields': ['asset_path']}},
    'editor.inspect_pie_character_runtime': {'access': 'read', 'world': 'pie'},
    'editor.repair_blueprint_function_references': {'scope': {'fields': ['asset_path']}, 'completion': 'verified_save'},
    'editor.configure_boolean_pose_overlay': {'scope': {'fields': ['blueprint_path']}, 'completion': 'verified_save'},
    'animation.add_animation_layer_boolean_input': {'scope': {'fields': ['blueprint_path']}},
    'animation.apply_try_weapon_animation_fallbacks': {'scope': {'fields': ['blueprint_paths']}},
    'animation.bind_backward_recoil_additive_inputs': {'scope': {'fields': ['blueprint_path']}},
    'animation.build_weapon_animation_graph': {'scope': {'fields': ['blueprint_path']}},
    'animation.capture_animation_pose': {'world': 'pie'},
    'animation.capture_backward_recoil_alpha_samples': {'world': 'pie'},
    'animation.configure_character_rifle_actions': {'scope': {'fields': ['character_blueprint_path']}},
    'animation.configure_continuous_bone_rotation': {'scope': {'fields': ['blueprint_path']}},
    'animation.configure_control_rig_anim_graph_node': {'scope': {'fields': ['blueprint_path']}},
    'animation.configure_weapon_camera_recoil': {'scope': {'fields': ['blueprint_path']}},
    'animation.configure_weapon_recoil_animation_source': {'scope': {'fields': ['blueprint_path']}},
    'animation.copy_animation_skeleton_metadata': {'scope': {'fields': ['target_skeleton_path']}},
    'skeleton_migration.restore_reference_hierarchy': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['skeleton_path']}, 'completion': 'verified_save'},
    'skeleton_migration.transfer_mesh_binding': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['mesh_paths']}, 'completion': 'verified_save'},
    'skeleton_migration.inspect_sequence_channels': {'access': 'read', 'world': 'editor', 'completion': 'observed'},
    'skeleton_migration.inspect_skeletal_meshes_batch': {'access': 'read', 'world': 'any', 'completion': 'observed'},
    'skeleton_migration.setup_compatible_skeletons': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['skeleton_path']}, 'completion': 'verified_save'},
    'skeleton_migration.set_skeleton_sockets': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['skeleton_path']}, 'completion': 'verified_save'},
    'skeleton_migration.retarget_sequences_to_skeleton': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['sequence_paths']}, 'completion': 'verified_save'},
    'skeleton_migration.add_pose_followers': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['blueprint_path']}, 'completion': 'verified_save'},
    'skeleton_migration.copy_slot_groups': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['target_skeleton_path']}, 'completion': 'verified_save'},
    'skeleton_migration.rebuild_authored_poses': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['sequence_paths']}, 'completion': 'verified_save'},
    'skeleton_migration.rebind_animation_assets_skeleton': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['asset_paths']}, 'completion': 'verified_save'},
    'skeleton_migration.replace_blueprint_skeletal_meshes': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['blueprint_path']}, 'completion': 'verified_save'},
    'skeleton_migration.rebind_physics_asset_preview_mesh': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['physics_asset_path']}, 'completion': 'verified_save'},
    'animation.create_animation_slice': {'scope': {'fields': ['destination_path']}},
    'animation.create_backward_additive_animation': {'scope': {'fields': ['destination_path']}},
    'animation.create_control_rig_anim_graph_node': {'scope': {'fields': ['blueprint_path']}},
    'animation.create_equipment_action_montages': {'scope': {'fields': ['target_paths']}},
    'animation.create_lyra_rifle_character_montages': {'scope': {'fields': ['target_root']}},
    'animation.create_rifle_magazine_reload_animation': {'scope': {'fields': ['animation_path', 'montage_path', 'definition_path']}},
    'animation.export_animation_blueprint_graphs': {'access': 'read'},
    'animation.get_pie_character_motion_capture_status': {'access': 'read'},
    'animation.get_pie_input_sequence_status': {'access': 'read'},
    'animation.get_pie_montage_motion_capture_status': {'access': 'read'},
    'animation.hold_animation_bone_tracks': {'scope': {'fields': ['animation_path']}},
    'animation.replace_animation_bone_tracks': {'scope': {'fields': ['animation_path']}},
    'animation.inspect_animation_bone_track_keys': {'access': 'read'},
    'animation.inspect_backward_recoil_context': {'access': 'read'},
    'animation.inspect_pie_arm_pose': {'access': 'read'},
    'animation.limit_hand_swing_tracks': {'scope': {'fields': ['animation_paths']}},
    'animation.merge_recoil_into_full_body_additives': {'scope': {'fields': ['interface_path', 'base_path', 'main_path', 'dependent_paths']}},
    'animation.configure_split_body_recoil': {'scope': {'fields': ['main_path', 'animation_path']}},
    'animation.move_split_recoil_to_layers': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['main_path', 'base_path']}, 'completion': 'verified_save'},
    'animation.configure_continuous_body_recoil': {'scope': {'fields': ['base_path', 'main_path', 'animation_path']}},
    'animation.migrate_animation_data_accesses': {'scope': {'fields': ['blueprint_paths']}},
    'animation.probe_animation_assets': {'access': 'read'},
    'animation.probe_animation_blueprint': {'access': 'read'},
    'animation.probe_animation_bone_trajectories': {'access': 'read'},
    'animation.probe_animation_component_poses': {'access': 'read'},
    'animation.probe_animation_instance_runtime': {'access': 'read'},
    'animation.probe_animation_property_access_paths': {'access': 'read'},
    'animation.probe_pie_character_animation_runtime': {'access': 'read'},
    'animation.probe_python_api': {'access': 'read'},
    'animation.rebind_animation_blueprint_interface': {'scope': {'fields': ['blueprint_path']}},
    'animation.rebuild_arm_twist_tracks': {'scope': {'fields': ['animation_paths']}},
    'animation.rebuild_backward_recoil_animation': {'scope': {'fields': ['animation_path']}},
    'animation.rebuild_blend_space_skeleton': {'scope': {'fields': ['blend_space_path']}},
    'animation.rebuild_ik_foot_tracks': {'scope': {'fields': ['animation_paths']}},
    'animation.remap_animation_blueprint_blend_profiles': {'scope': {'fields': ['blueprint_path']}},
    'animation.remap_animation_blueprint_class_references': {'scope': {'fields': ['blueprint_path']}},
    'animation.remap_animation_sequence_notify_classes': {'scope': {'fields': ['animation_path']}},
    'animation.rename_animation_blueprint_variables': {'scope': {'fields': ['blueprint_path']}},
    'animation.repair_main_anim_instance_accesses': {'scope': {'fields': ['blueprint_path']}},
    'animation.repair_raise_weapon_after_firing_transition': {'scope': {'fields': ['blueprint_path']}},
    'animation.replace_montage_animation_references': {'scope': {'fields': ['montage_path']}},
    'animation.restore_animation_from_source': {'scope': {'fields': ['destination_path']}},
    'animation.restore_lyra_stop_pose': {'scope': {'fields': ['blueprint_path']}},
    'animation.retarget_missing_animations': {'scope': {'fields': ['target_path']}},
    'animation.rewrite_animation_node_binding_paths': {'scope': {'fields': ['blueprint_path']}},
    'animation.rewrite_animation_property_access_paths': {'scope': {'fields': ['blueprint_paths']}},
    'animation.sample_recoil_runtime': {'world': 'pie', 'input_rules': {'properties': {'action': {'type': 'string', 'enum': ['start', 'status', 'stop']}, 'seconds': {'minimum': 0.001, 'maximum': 60}, 'offset': {'minimum': 0}, 'limit': {'minimum': 0, 'maximum': 1200}}}},
    'animation.sample_backward_recoil_runtime': {'world': 'pie', 'input_rules': {'properties': {'action': {'type': 'string', 'enum': ['start', 'status']}}}},
    'animation.sample_weapon_handling_runtime': {'world': 'pie', 'input_rules': {'properties': {'action': {'type': 'string', 'enum': ['start', 'status', 'equip']}, 'seconds': {'minimum': 0, 'maximum': 60}}, 'if': {'properties': {'action': {'const': 'equip'}}, 'required': ['action']}, 'then': {'required': ['equipment_class_path'], 'properties': {'equipment_class_path': {'minLength': 1}}}}},
    'animation.set_animation_blueprint_preview_mesh': {'scope': {'fields': ['blueprint_path']}},
    'animation.set_animation_blueprint_skeletons': {'scope': {'fields': ['blueprint_paths']}},
    'animation.set_animation_folder_preview_meshes': {'scope': {'fields': ['folder_path']}},
    'animation.set_animation_sequence_preview_meshes': {'scope': {'fields': ['animation_paths']}},
    'animation.simplify_animation_data_accesses': {'scope': {'fields': ['blueprint_paths']}},
    'animation.start_locomotion_runtime_probe': {'access': 'read', 'world': 'any'},
    'animation.stop_locomotion_runtime_probe': {'access': 'read', 'world': 'any'},
    'animation.submit_character_diagnostic_inputs': {'world': 'pie'},
    'animation_graph.capture_monster_stagger_samples': {'world': 'pie'},
    'animation_graph.author_grounded_animation': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['asset_paths']}, 'completion': 'verified_save'},
    'animation_graph.restore_character_directional_cycle': {'scope': {'fields': ['base_layer_path', 'child_layer_paths']}},
    'animation_graph.create_mass_presentation_variant': {'scope': {'fields': ['destination_root']}},
    'animation_graph.configure_special_infected_actions': {'scope': {'fields': ['asset_path']}, 'world': 'editor', 'completion': 'verified_save'},
    'animation_graph.build_special_infected_assets': {'scope': {'fields': ['destination_root', 'prefab_root']}, 'world': 'editor', 'completion': 'verified_save'},
    'animation_graph.import_special_infected_prefabs': {'scope': {'fields': ['destination_root', 'prefab_root']}, 'world': 'editor', 'completion': 'verified_save'},
    'animation_graph.create_slime_assets': {'scope': {'fields': ['destination_root']}, 'world': 'editor', 'completion': 'verified_save'},
    'animation_graph.inspect_mass_scene_population': {'access': 'read'},
    'animation_graph.inspect_mass_variation_network': {'access': 'read'},
    'animation_graph.prepare_in_place_cycles': {'scope': {'fields': ['asset_paths']}},
    'app.CaptureAssetImage': {'scope': {'kind': 'session'}},
    'app.CaptureEditorImage': {'scope': {'kind': 'session'}},
    'app.CaptureViewport': {'scope': {'kind': 'session'}},
    'app.FocusOnActors': {'scope': {'kind': 'session'}},
    'app.GetCameraTransform': {'access': 'read'},
    'app.GetContentBrowserPath': {'access': 'read'},
    'app.GetOpenAssets': {'access': 'read'},
    'app.GetSelectedActors': {'access': 'read'},
    'app.GetSelectedAssets': {'access': 'read'},
    'app.IsPIERunning': {'access': 'read'},
    'app.OpenEditorForAsset': {'scope': {'kind': 'session'}},
    'app.SelectActors': {'scope': {'kind': 'session'}},
    'app.SelectAssets': {'scope': {'kind': 'session'}},
    'app.SetCameraTransform': {'scope': {'kind': 'session'}},
    'app.SetContentBrowserPath': {'scope': {'kind': 'session'}},
    'retarget.configure_hand_contact_retargeters': {'scope': {'fields': ['retargeter_paths', 'target_rig_path']}},
    'slate_inspector_toolset.Snapshot': {'access': 'read', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'slate_inspector_toolset.Click': {'scope': {'kind': 'session'}, 'completion': 'observed'},
    'slate_inspector_toolset.Type': {'scope': {'kind': 'session'}, 'completion': 'observed'},
    'slate_inspector_toolset.PressKey': {'scope': {'kind': 'session'}, 'completion': 'observed'},
    'asset.can_edit_asset': {'access': 'read'},
    'asset.create_folder': {'scope': {'fields': ['path']}},
    'asset.delete': {'scope': {'fields': ['path']}},
    'asset.duplicate': {'scope': {'fields': ['new_path']}},
    'asset.exists': {'access': 'read'},
    'asset.find_assets': {'access': 'read'},
    'asset.get_asset_class': {'access': 'read'},
    'asset.get_asset_tags': {'access': 'read'},
    'asset.get_dependencies': {'access': 'read'},
    'asset.get_referencers': {'access': 'read'},
    'asset.is_checked_out': {'access': 'read'},
    'asset.is_dirty': {'access': 'read'},
    'asset.list_folders': {'access': 'read'},
    'asset.move': {'scope': {'fields': ['path', 'new_path']}},
    'asset.update_metadata_tags': {'scope': {'fields': ['asset_path']}},
    'assets.configure_monster_blood_residue': {'scope': {'fields': ['settings_path']}},
    'assets.create_missing_path_recovery_redirector': {'scope': {'fields': ['source_package']}},
    'assets.delete_asset_redirectors': {'scope': {'fields': ['asset_paths']}},
    'assets.delete_metadata_only_package': {'scope': {'fields': ['package_path']}},
    'assets.fixup_redirector_references_batch': {'scope': {'fields': ['referencer_paths']}},
    'assets.inspect_animation_access_errors': {'access': 'read'},
    'assets.inspect_asset_packages': {'access': 'read'},
    'assets.inspect_content_dependency_integrity': {'access': 'read'},
    'assets.inspect_external_actor_package_metadata': {'access': 'read'},
    'assets.inspect_external_actor_packages': {'access': 'read'},
    'assets.inspect_external_object_package_metadata': {'access': 'read'},
    'assets.inspect_foliage_base_cache': {'access': 'read'},
    'assets.inspect_loaded_package_soft_paths': {'access': 'read'},
    'assets.inspect_native_dependency_packages': {'access': 'read'},
    'assets.inspect_native_package_referencers': {'access': 'read'},
    'assets.inspect_package_objects': {'access': 'read'},
    'assets.inspect_physics_asset_material_bindings': {'access': 'read'},
    'assets.inspect_pose_asset_source_guids': {'access': 'read'},
    'assets.modernize_deprecated_blueprint_nodes': {'scope': {'fields': ['asset_path']}},
    'assets.normalize_material_auxiliary_data': {'scope': {'fields': ['asset_paths']}},
    'assets.refresh_asset_registry_folders': {'scope': {'fields': ['folder_paths']}},
    'assets.refresh_blueprint_reflection_metadata': {'scope': {'fields': ['asset_path']}},
    'assets.remap_missing_soft_object_paths': {'scope': {'fields': ['referencer_paths']}},
    'assets.remap_package_metadata_owner_paths': {'scope': {'fields': ['package_path']}},
    'assets.remove_unreferenced_loaded_redirectors': {'scope': {'fields': ['asset_paths']}},
    'assets.repair_animation_property_queries': {'scope': {'rows': ['operations', 'asset']}},
    'assets.repair_foliage_base_cache': {'scope': {'fields': ['world_package']}},
    'assets.repair_missing_animation_skeleton': {'scope': {'fields': ['asset_path']}},
    'assets.repair_pose_asset_source_guids': {'scope': {'rows': ['expected_reports', 'asset']}},
    'assets.resave_assets': {'scope': {'fields': ['asset_paths']}},
    'assets.update_pose_assets_from_source': {'scope': {'rows': ['expected_reports', 'asset']}},
    'blueprint.add_blueprint_comment_node': {'scope': {'fields': ['graph_path']}},
    'blueprint.create_blueprint_graph_node': {'scope': {'fields': ['graph_path']}},
    'blueprint.configure_blueprint_function_thread_safety': {'scope': {'fields': ['blueprint_path']}},
    'blueprint.rename_animation_blueprint_function': {'access': 'write', 'world': 'editor', 'scope': {'fields': ['blueprint_path']}, 'completion': 'verified_save'},
    'blueprint.configure_control_rig_curve_alpha': {'scope': {'fields': ['blueprint_path']}},
    'blueprint.edit_blueprint_graph_comments': {'scope': {'fields': ['graph_path']}},
    'blueprint.inspect_blueprint_graph': {'access': 'read', 'input_rules': {'properties': {'view': {'type': 'string', 'enum': ['overview', 'logic', 'geometry'], 'default': 'overview'}, 'node_guids': {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 128, 'default': []}, 'offset': {'type': 'integer', 'minimum': 0, 'default': 0}, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 128, 'default': 40}, 'expected_snapshot': {'type': 'string', 'default': ''}}, 'if': {'properties': {'offset': {'minimum': 1}}, 'required': ['offset']}, 'then': {'required': ['expected_snapshot'], 'properties': {'expected_snapshot': {'minLength': 1}}}}},
    'blueprint.inspect_owned_objects': {'access': 'read'},
    'blueprint.format_blueprint_graph': {'scope': {'fields': ['graph_path']}},
    'blueprint.remove_blueprint_comment_node': {'scope': {'fields': ['graph_path']}},
    'blueprint.set_blueprint_node_positions': {'scope': {'fields': ['graph_path']}},
    'blueprint.route_blueprint_graph_connection': {'scope': {'fields': ['graph_path']}},
    'control_rig.add_pose_controls': {'scope': {'fields': ['asset_path']}},
    'control_rig.apply_baked_bone_deltas': {'scope': {'fields': ['baked_path']}},
    'control_rig.bake_control_rig_animation': {'scope': {'fields': ['animation_path']}},
    'control_rig.build_hand_retarget_sequences': {'scope': {'fields': ['write_paths']}},
    'control_rig.bake_hand_retarget_sequences': {'scope': {'fields': ['write_paths']}},
    'control_rig.build_pose_control_keys': {'scope': {'fields': ['animation_path']}},
    'control_rig.capture_attachment_pose': {'access': 'pie', 'world': 'pie', 'scope': {'kind': 'session'}},
    'control_rig.configure_control_rig_graph': {'scope': {'fields': ['asset_path']}},
    'control_rig.configure_sequence_animation_source': {'scope': {'fields': ['sequence_path']}},
    'control_rig.replace_sequence_animation_references': {'scope': {'fields': ['sequence_path']}},
    'control_rig.configure_sequence_attachment_animation': {'scope': {'fields': ['sequence_path']}},
    'control_rig.restore_sequence_fk_reference': {'scope': {'fields': ['sequence_path']}, 'world': 'editor', 'completion': 'verified_save'},
    'control_rig.set_sequence_control_local_keys': {'scope': {'fields': ['sequence_path']}, 'world': 'editor', 'completion': 'verified_save'},
    'control_rig.process_dual_arm_body_pose': {'scope': {'fields': ['write_paths']}, 'world': 'editor', 'completion': 'verified_save', 'input_rules': {'properties': {'action': {'enum': ['capture', 'inspect', 'bake', 'finalize', 'prepare_action']}}}},
    'control_rig.configure_sequence_rig': {'scope': {'fields': ['sequence_path']}},
    'control_rig.convert_component_mesh_grips': {'scope': {'fields': ['mesh_path']}},
    'control_rig.create_attachment_preview_animation': {'scope': {'fields': ['destination_path']}},
    'control_rig.create_control_rig': {'scope': {'fields': ['asset_path']}},
    'control_rig.create_control_rig_sequence': {'scope': {'fields': ['sequence_path']}},
    'control_rig.create_sequence_attachment': {'scope': {'fields': ['sequence_path']}},
    'control_rig.inspect_authoring_api': {'access': 'read'},
    'control_rig.inspect_control_rig_controls': {'access': 'read'},
    'control_rig.inspect_control_rig_graph': {'access': 'read'},
    'control_rig.inspect_control_rig_reference': {'access': 'read'},
    'control_rig.inspect_mesh_bounds': {'access': 'read'},
    'control_rig.inspect_sequence_bindings': {'access': 'read'},
    'control_rig.prepare_weapon_action_review': {'scope': {'fields': ['sequence_path']}, 'world': 'editor', 'completion': 'verified_save'},
    'control_rig.configure_weapon_actions': {'scope': {'fields': ['write_paths']}, 'world': 'editor', 'completion': 'verified_save'},
    'control_rig.prepare_weapon_action_wrist': {'scope': {'fields': ['write_paths']}, 'world': 'editor', 'completion': 'verified_save'},
    'control_rig.apply_saved_fire_grip': {'scope': {'fields': ['write_paths']}, 'world': 'editor', 'completion': 'verified_save'},
    'control_rig.review_weapon_action': {'scope': {'fields': ['write_paths']}, 'world': 'editor', 'completion': 'verified_save',
                                         'input_rules': {'properties': {'operation': {'enum': ['inspect', 'fit', 'open', 'accept', 'skip']},
                                                                        'action': {'enum': ['equip', 'reload', 'reload_start', 'reload_end']},
                                                                        'next_action': {'enum': ['', 'equip', 'reload', 'reload_start', 'reload_end']}}}},
    'control_rig.normalize_authoring_bindings': {'scope': {'fields': ['sequence_path']}},
    'control_rig.prepare_animation_sequence': {'scope': {'fields': ['sequence_path']}},
    'control_rig.remap_animation_bone_times': {'scope': {'fields': ['animation_path']}},
    'control_rig.set_sequence_attachment_transform': {'scope': {'fields': ['sequence_path']}},
    'control_rig.set_sequence_spawn_range': {'scope': {'fields': ['sequence_path']}},
    'editor.add_animation_notify_events': {'scope': {'fields': ['asset_path']}},
    'editor.inspect_animation_curve_data': {'access': 'read'},
    'editor.rename_animation_curve': {'scope': {'fields': ['asset_paths']}, 'world': 'editor'},
    'editor.copy_animation_float_curves': {'scope': {'fields': ['target_paths']}, 'world': 'editor'},
    'editor.bind_niagara_channel_reader': {'scope': {'fields': ['system_path']}},
    'editor.capture_niagara_preview': {'world': 'pie'},
    'editor.configure_persistent_projectile_tracer': {'scope': {'fields': ['channel_path', 'system_path']}},
    'editor.configure_projectile_impact_system': {'scope': {'fields': ['channel_path', 'system_path', 'material_path']}},
    'editor.configure_projectile_tracer_finish': {'scope': {'fields': ['channel_path', 'system_path']}},
    'editor.configure_static_mesh_surface_collision': {'scope': {'fields': ['mesh_path']}},
    'editor.create_animation_set_retargeter': {'scope': {'fields': ['source_rig_path', 'retargeter_path']}},
    'editor.create_asset_with_factory': {'scope': {'fields': ['asset_path']}},
    'editor.run_automation_tests': {'access': 'pie'},
    'editor.configure_pie_session': {'access': 'pie', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'editor.create_channel_sprite_system': {'scope': {'fields': ['channel_path', 'system_path']}},
    'editor.configure_inner_outline_material': {'scope': {'fields': ['material_path']}},
    'editor.configure_outer_outline_material': {'scope': {'fields': ['material_path']}},
    'editor.configure_pbr_neutral_tonemapper': {'scope': {'fields': ['material_path']}},
    'editor.create_primitive_texture_blend_material': {'scope': {'fields': ['material_path']}},
    'editor.create_projectile_sprite_material': {'scope': {'fields': ['material_path']}},
    'editor.create_static_mesh_grid_graph': {'scope': {'fields': ['graph_path']}},
    'editor.create_static_mesh_points_graph': {'scope': {'fields': ['graph_path']}},
    'editor.frame_texture_thumbnails': {'scope': {'fields': ['asset_paths']}},
    'editor.get_niagara_capture_status': {'access': 'read'},
    'editor.record_pie_player_view': {'access': 'pie', 'world': 'pie', 'scope': {'kind': 'session'}, 'completion': 'activity'},
    'editor.get_pie_view_recording_status': {'access': 'read'},
    'editor.import_animation_fbx': {'scope': {'fields': ['asset_path']}},
    'editor.import_files_from_directory': {'scope': {'fields': ['destination_path']}},
    'editor.import_skeletal_animation_set': {'scope': {'fields': ['destination_path']}},
    'editor.inspect_animation_float_curves': {'access': 'read'},
    'editor.inspect_animation_montage_segments': {'access': 'read'},
    'editor.inspect_animation_notifies': {'access': 'read'},
    'editor.inspect_animation_notify_properties': {'access': 'read'},
    'editor.inspect_asset_properties': {'access': 'read'},
    'editor.inspect_blueprint_class_defaults': {'access': 'read'},
    'editor.inspect_control_rig_graphs': {'access': 'read'},
    'editor.inspect_dirty_packages': {'access': 'read'},
    'editor.inspect_material_statistics': {'access': 'read'},
    'editor.inspect_mesh_lod_statistics': {'access': 'read', 'world': 'editor'},
    'editor.export_skeletal_mesh_fbx': {'access': 'read', 'world': 'editor', 'completion': 'observed'},
    'editor.open_projectile_preview': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'editor.inspect_projectile_preview': {'access': 'read', 'world': 'editor', 'completion': 'observed'},
    'editor.inspect_niagara_graphs': {'access': 'read'},
    'editor.inspect_niagara_parameters': {'access': 'read'},
    'editor.configure_niagara_parameters': {'scope': {'fields': ['system_path']}},
    'editor.configure_niagara_burst_layer': {'scope': {'fields': ['system_path']}},
    'editor.configure_niagara_particle_stage': {'scope': {'fields': ['system_path']}},
    'editor.create_particle_surface_material': {'scope': {'fields': ['material_path']}},
    'editor.inspect_pie_actor_properties': {'access': 'read'},
    'editor.inspect_pie_actor_skeletal_bones': {'access': 'read'},
    'editor.inspect_pie_bone_alignment': {'access': 'read'},
    'editor.inspect_pie_characters': {'access': 'read'},
    'editor.inspect_pie_hand_attachments': {'access': 'read'},
    'editor.inspect_pie_niagara_system': {'access': 'read'},
    'editor.inspect_pie_player_control': {'access': 'read'},
    'editor.inspect_pie_static_mesh_instances': {'access': 'read'},
    'editor.inspect_skeletal_mesh_skinning': {'access': 'read'},
    'editor.configure_sound_cue': {'scope': {'fields': ['asset_path']}},
    'editor.inspect_sound_assets': {'access': 'read'},
    'editor.inspect_static_mesh_bounds': {'access': 'read'},
    'editor.reimport_static_mesh': {'scope': {'fields': ['asset_path']}},
    'editor.invoke_pie_object_function': {'summary': '调用所属 PIE 世界对象的反射函数'},
    'editor.move_animation_notify_event': {'scope': {'fields': ['asset_path']}},
    'editor.probe_pie_character_ground_contacts': {'access': 'read'},
    'editor.refresh_material_instances': {'scope': {'fields': ['asset_paths']}},
    'editor.reimport_texture': {'scope': {'fields': ['asset_path']}},
    'editor.reload_assets_from_disk': {'scope': {'fields': ['asset_paths']}},
    'editor.remove_empty_animation_notify_track': {'scope': {'fields': ['asset_path']}},
    'editor.remove_input_action_mappings': {'scope': {'fields': ['mapping_context_path']}},
    'editor.replace_animation_float_curve': {'scope': {'fields': ['asset_path']}},
    'editor.replace_animation_notify_track': {'scope': {'fields': ['asset_path']}},
    'editor.retime_single_action_montage': {'scope': {'fields': ['asset_path']}},
    'editor.set_asset_object_property': {'scope': {'fields': ['asset_path']}},
    'editor.set_asset_transform_property': {'scope': {'fields': ['asset_path']}},
    'editor.set_blueprint_class_defaults': {'scope': {'fields': ['asset_path']}},
    'editor.set_instanced_struct_array': {'scope': {'fields': ['asset_path']}},
    'editor.set_niagara_channel_reader_frame_mode': {'scope': {'fields': ['system_path']}},
    'editor.set_niagara_pin_default': {'scope': {'fields': ['system_path']}},
    'editor.set_niagara_spawn_update_mode': {'scope': {'fields': ['system_path']}},
    'editor.set_struct_array_object': {'scope': {'fields': ['object_path']}},
    'external.animation.find_socket': {'access': 'read'},
    'external.animation.get_anim_sequence_info': {'access': 'read'},
    'external.animation.get_skeletal_mesh_info': {'access': 'read'},
    'external.animation.get_skeleton_info': {'access': 'read'},
    'external.animation.list_curves': {'access': 'read'},
    'external.animation.list_notifies': {'access': 'read'},
    'external.animation.list_notify_tracks': {'access': 'read'},
    'external.animation.list_sockets': {'access': 'read'},
    'external.animation.list_sync_markers': {'access': 'read'},
    'external.control_rig.get_control_rig_info': {'access': 'read'},
    'external.data_table.does_row_exist': {'access': 'read'},
    'external.data_table.get_column_names': {'access': 'read'},
    'external.data_table.get_rows_as_json': {'access': 'read'},
    'external.data_table.replace_rows': {'scope': {'fields': ['asset_path']}},
    'external.editor.close_asset_editor': {'scope': {'kind': 'session'}},
    'external.editor.get_open_assets': {'access': 'read'},
    'external.editor.get_selected_assets': {'access': 'read'},
    'external.editor.open_editor_for_asset': {'scope': {'kind': 'session'}},
    'cinematic.configure_motion_demo_debug': {'world': 'pie'},
    'external.game.add_input_action': {'scope': {'fields': ['asset_path']}},
    'external.game.add_input_mapping': {'scope': {'fields': ['mapping_context_path']}},
    'external.layer.get_actors_in_layer': {'access': 'read'},
    'external.layer.list_layers': {'access': 'read'},
    'external.level.list_level_actors': {'access': 'read'},
    'external.level_sequence.close_sequencer': {'scope': {'kind': 'session'}},
    'external.level_sequence.get_sequence_info': {'access': 'read'},
    'external.level_sequence.open_in_sequencer': {'scope': {'kind': 'session'}},
    'external.retarget.get_ik_rig_info': {'access': 'read'},
    'external.util.get_cvar': {'access': 'read'},
    'external.util.get_output_log': {'access': 'read'},
    'external.util.get_project_info': {'access': 'read'},
    'external.util.get_viewport_camera': {'access': 'read'},
    'external.util.is_in_pie': {'access': 'read'},
    'external.util.list_class_properties': {'access': 'read'},
    'external.util.list_enum_values': {'access': 'read'},
    'external.util.print_message': {'scope': {'kind': 'session'}},
    'external.util.set_cvar': {'scope': {'kind': 'session'}},
    'external.util.set_log_verbosity': {'scope': {'kind': 'session'}},
    'hit.inspect_blood_residue': {'access': 'read'},
    'hit.inspect_physics_asset_constraints': {'access': 'read'},
    'hit.inspect_pie_audio_device': {'access': 'read'},
    'hit.inspect_player_weapon_hit_state': {'access': 'read'},
    'hit.inspect_skeletal_hit_reaction_capture': {'access': 'read'},
    'hit.inspect_skeletal_physics_state': {'access': 'read'},
    'hit.inspect_zombie_gib_presentation': {'access': 'read'},
    'hit.preview_blood_residue': {'world': 'pie'},
    'hit.spawn_inspection_projectile': {'world': 'pie'},
    'hit.spawn_mass_hit_acceptance_population': {'world': 'pie'},
    'hit.start_blood_residue_capture': {'world': 'pie'},
    'hit.start_player_weapon_hit_capture': {'world': 'pie'},
    'hit.start_skeletal_hit_reaction_capture': {'world': 'pie'},
    'hud.set_input_action_keys': {'scope': {'fields': ['mapping_context_path']}},
    'logs_toolset.SetVerbosity': {'scope': {'kind': 'session'}},
    'melee.inspect_melee_sources': {'access': 'read'},
    'melee.inspect_upper_body_mask': {'access': 'read'},
    'object.get_class': {'access': 'read'},
    'object.get_properties': {'access': 'read'},
    'object.list_properties': {'access': 'read', 'input_rules': {'properties': {'query': {'type': 'string', 'default': ''}, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 128, 'default': 24}, 'offset': {'type': 'integer', 'minimum': 0, 'default': 0}, 'expected_version': {'type': 'string', 'default': ''}}, 'if': {'required': ['offset'], 'properties': {'offset': {'minimum': 1}}}, 'then': {'required': ['expected_version'], 'properties': {'expected_version': {'minLength': 1}}}}},
    'object.search_subclasses': {'access': 'read'},
    'preview.inspect_animation_transition_capture': {'access': 'read'},
    'preview.inspect_mass_population_benchmark': {'access': 'read'},
    'retarget.inspect_animation_poses': {'access': 'read'},
    'retarget.inspect_retargeter': {'access': 'read'},
    'rigid.inspect_reference_attachment': {'access': 'read'},
    'rigid.inspect_static_mesh_geometry': {'access': 'read'},
    'rigid.scale_static_mesh_region_height': {'scope': {'fields': ['mesh_path']}},
    'runtime.configure_mcp_resources': {'access': 'pie', 'world': 'any', 'input_rules': {'properties': {'profile': {'enum': ['HighThroughput', 'Balanced', 'Economy', 'GamingBackground'], 'description': '宿主资源档位'}}}},
    'runtime.inspect_mcp_dependencies': {'access': 'read'},
    'runtime.inspect_mcp_resources': {'access': 'read'},
    'runtime.profile_scene_gpu': {'access': 'pie', 'world': 'any', 'scope': {'kind': 'session'}},
    'runtime.inspect_scene_frame_metrics': {'access': 'read'},
    'runtime.capture_memory_report': {'access': 'pie', 'world': 'any', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'runtime.apply_scene_quality': {'access': 'pie', 'world': 'pie', 'scope': {'kind': 'session'}},
    'runtime.configure_scene_test_view': {'access': 'write', 'world': 'pie'},
    'traversal.configure_traversal_contact_points': {'scope': {'rows': ['points', 'montage']}},
    'traversal.configure_traversal_montages': {'scope': {'fields': ['destination_paths']}},
    'traversal.inspect_pie_traversal_contact_points': {'access': 'read'},
    'traversal.inspect_traversal_montage_windows': {'access': 'read'},
    'animation.set_animation_asset_preview_meshes': {'scope': {'fields': ['asset_root']}},
    'animation.replace_lyra_animation_references': {'scope': {'fields': ['source_root', 'target_root'], 'referencers': True}},
    'animation.clean_retargeted_animation_dependencies': {'scope': {'fields': ['root_path', 'compression_target_path']}},
    'animation.finalize_animation_runtime_assets': {'scope': {'fields': ['notify_source_paths', 'notify_target_paths', 'rebuild_animation_paths']}},
    'editor.migrate_actor_blueprint': {'scope': {'fields': ['source_path', 'destination_path', 'level_paths'], 'referencers': True}},
    'editor.spawn_static_mesh_batch': {'scope': {'fields': ['expected_level']}},
    'editor.remove_scene_actors': {'scope': {'fields': ['expected_level', 'actor_paths']}},
    'editor.set_scene_actor_collision': {'scope': {'fields': ['expected_level', 'actor_paths']}},
    'editor.generate_and_inspect_pcg': {'scope': {'fields': ['actor_path', 'expected_level']}},
    'editor.duplicate_loaded_actors_to_current_level': {'scope': {'fields': ['actor_paths']}},
    'editor.reimport_sound_waves': {'scope': {'fields': ['destination_path']}},
    'level.break_level_instance_to_current_level': {'scope': {'fields': ['level_instance_path']}},
    'scene.remove_from_scene': {'scope': {'fields': ['actor']}},
    'rigid.configure_rigid_blueprint_part': {'scope': {'fields': ['leader_node_path', 'slot_node_path']}},
    'assets.delete_unreferenced_asset_packages': {'scope': {'fields': ['asset_paths']}},
    'assets.delete_unreferenced_project_assets': {'scope': {'fields': ['asset_paths']}},
    'editor.configure_action_montage': {'scope': {'fields': ['asset_path']}},
    'editor.configure_animation_montage_selector': {'scope': {'fields': ['blueprint_path']}},
    'assets.rebuild_loaded_actor_construction': {'scope': {'fields': ['actor_paths']}},
    'assets.clean_unreferenced_redirectors_in_folder': {'scope': {'fields': ['folder_path']}},
    'assets.make_current_editor_level_explicit': {'scope': {'fields': ['expected_package']}},
    'assets.move_partitioned_world': {'scope': {'fields': ['source_package', 'destination_package']}},
    'assets.review_missing_soft_paths': {'scope': {'fields': ['package_path']}},
    'assets.check_editor_map': {'scope': {'fields': ['package_path']}, 'world': 'editor'},
    'assets.inspect_map_meshes': {'scope': {'fields': ['expected_level','package_paths']}, 'world': 'editor', 'access': 'write'},
    'assets.fixup_external_actor_redirector_references': {'scope': {'fields': ['asset_paths', 'referencer_paths']}},
    'assets.rewrite_external_actor_content_prefix': {'scope': {'fields': ['referencer_paths']}},
    'assets.fixup_redirector_references': {'scope': {'fields': ['asset_paths'], 'referencers': True}},
    'assets.fixup_redirector_referencers': {'scope': {'fields': ['asset_paths'], 'referencers': True}},
    'assets.delete_ownerless_external_object_packages': {'scope': {'fields': ['package_paths']}},
    'assets.delete_ownerless_external_actor_packages': {'scope': {'fields': ['package_paths']}},
    'assets.import_asset_pack_archive': {'scope': {'fields': ['destination_root']}},
    'animation_graph.configure_actor_animation_blueprint': {'scope': {'fields': ['actor_blueprint_path']}},
    'hit.create_blood_residue_material': {'scope': {'fields': ['material_path']}},
    'hit.rebuild_monster_blood_system': {'scope': {'fields': ['channel_path', 'system_path', 'spray_material_path', 'splash_material_path', 'mist_material_path']}},
    'melee.stage_upper_body_blend': {'scope': {'fields': ['blueprint_path']}},
    'melee.register_melee_equipment': {'scope': {'fields': ['catalog_path']}},
    'melee.create_melee_equipment': {'scope': {'fields': ['definition_path', 'blueprint_path', 'animation_blueprint_path', 'character_layer_path', 'catalog_path']}},
    'melee.create_melee_attack': {'scope': {'fields': ['sequence_path', 'montage_path']}},
    'melee.create_rigid_equipment_mesh': {'scope': {'fields': ['mesh_path']}},
    'melee.stage_character_aim_gate': {'scope': {'fields': ['blueprint_path', 'node_path']}},
    'retarget.retarget_sequences': {'scope': {'fields': ['target_folder', 'rebuild_work_folder', 'referencer_paths']}},
    'retarget.set_retarget_pose_bone_rotations': {'scope': {'fields': ['asset_path']}},
    'external.retarget.batch_retarget': {'scope': {'fields': ['target_path']}},
    'external.retarget.add_retarget_chain': {'scope': {'fields': ['ik_rig_path']}},
    'editor.import_animation_library_batch': {'scope': {'rows': ['requests', 'asset_path']}},
    'editor.clone_retargeter_for_source_mesh': {'scope': {'fields': ['source_rig_path', 'retargeter_path']}},
    'editor.audit_animation_library_batch': {'access': 'read', 'world': 'any'},
    'external.retarget.auto_map_chains': {'scope': {'fields': ['retargeter_path']}},
    'retarget.open_new_assets_for_add': {'scope': {'fields': ['asset_paths']}},
    'hud.render_mesh_silhouettes': {'scope': {'kind': 'session'}},
    'editor.capture_niagara_asset': {'access': 'pie', 'world': 'pie', 'scope': {'kind': 'session'}},
    'editor.render_asset_thumbnails': {'scope': {'kind': 'session'}},
    'editor.capture_editor_screenshot': {'scope': {'kind': 'session'}},
    'editor.dispatch_slate_key': {'scope': {'kind': 'session'}},
    'editor.activate_slate_button': {'scope': {'kind': 'session'}},
    'control_rig.inspect_sequence_pose': {'scope': {'kind': 'session'}},
    'control_rig.compute_attachment_contacts': {'scope': {'kind': 'session'}},
    'control_rig.sample_animation_poses': {'scope': {'kind': 'session'}},
    'control_rig.set_background_budget': {'scope': {'kind': 'session'}},
    'control_rig.compute_palm_contact': {'scope': {'kind': 'session'}},
    'control_rig.sample_sequence_controls': {'scope': {'kind': 'session'}},
    'hit.run_monster_hit_reaction_regressions': {'scope': {'kind': 'session'}},
    'editor.rebind_asset_import_sources': {'scope': {'rows': ['requests', 'asset']}},
    'editor.import_font_faces': {'scope': {'rows': ['requests', 'destination']}},
    'assets.delete_unreferenced_uncontrolled_assets': {'scope': {'rows': ['expected_files', 'package']}},
    'assets.move_assets_preserving_external_actor_references': {'scope': {'rows': ['moves', ['source', 'destination']], 'referencers': True}},
    'assets.move_assets_batch': {'scope': {'rows': ['moves', ['source', 'destination']], 'referencers': True}},
    'assets.consolidate_verified_asset_copies': {'scope': {'rows': ['moves', ['source', 'destination']], 'referencers': True}},
    # UE 5.9 official toolsets: read-only / session-scoped / PIE-scoped policies
    'live_coding_toolset.EnableLiveCoding': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'live_coding_toolset.CompileLiveCoding': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'input_toolset.ApplyInput': {'access': 'write', 'world': 'pie', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'cheats_toolset.CallCheat': {'access': 'write', 'world': 'pie', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'config_settings_toolset.SetSupportedPlatforms': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'config_settings_toolset.SetSectionProperties': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'config_settings_toolset.SaveSection': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'config_settings_toolset.ResetSectionToDefaults': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'gameplay_tags_toolset.AddTag': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'gameplay_tags_toolset.RemoveTag': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'gameplay_tags_toolset.RenameTag': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'gameplay_tags_toolset.MoveTags': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'gameplay_tags_toolset.AddTagSource': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'rewind_debugger_toolset.OpenTraceFile': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'rewind_debugger_toolset.CloseTrace': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'rewind_debugger_toolset.SetScrubTime': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'rewind_debugger_toolset.SelectObject': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'rewind_debugger_toolset.CenterView': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'automation_test_toolset.DiscoverTests': {'access': 'read', 'world': 'editor', 'completion': 'observed'},
    'automation_test_toolset.RunTests': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'automation_test_toolset.RunTestsByFilter': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'automation_test_toolset.StopTests': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'undo_history_toolset.GetRecentTransactions': {'access': 'read', 'world': 'editor', 'completion': 'observed'},
    'undo_history_toolset.GetTransactionDetails': {'access': 'read', 'world': 'editor', 'completion': 'observed'},
    'undo_history_toolset.GetTransactionRecencyIndex': {'access': 'read', 'world': 'editor', 'completion': 'observed'},
    'undo_history_toolset.SearchTransactions': {'access': 'read', 'world': 'editor', 'completion': 'observed'},
    'csv_profiler_toolset.GetCsvInfo': {'access': 'read', 'world': 'any', 'completion': 'observed'},
    'csv_profiler_toolset.ListEvents': {'access': 'read', 'world': 'any', 'completion': 'observed'},
    'csv_profiler_toolset.ReadStatValues': {'access': 'read', 'world': 'any', 'completion': 'observed'},
    'csv_profiler_toolset.ReduceStat': {'access': 'read', 'world': 'any', 'completion': 'observed'},
    'csv_profiler_toolset.TopStats': {'access': 'read', 'world': 'any', 'completion': 'observed'},
    'blueprint_diff.diff_blueprint_html': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'blueprint_diff.diff_blueprint_revisions_html': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
    'blueprint_diff.diff_changelist_blueprints_html': {'access': 'write', 'world': 'editor', 'scope': {'kind': 'session'}, 'completion': 'observed'},
}

def source_inputs(definition):
    """/** @param definition\t领域模块 @return 同源结构化输入定义 */"""
    path = Path(__file__).resolve().parents[1] / (definition + ".py")
    if not path.is_file():
        return {}
    return _source_inputs_at_revision(str(path), path.stat().st_mtime_ns)


@lru_cache(maxsize=64)
def _source_inputs_at_revision(filename, revision):
    """/** @param filename\t工具定义文件 @param revision\t文件修改代次 @return 对应代次的输入结构 */"""
    path = Path(filename)
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "MCP_INPUTS" for target in node.targets):
            return ast.literal_eval(node.value)
    return {}


def expand_input_shape(schema):
    """/** @param schema\t同源输入结构 @return 内联当前参数需要的类型 */"""
    if isinstance(schema, dict):
        if "$ref" in schema:
            return expand_input_shape(INPUT_SHAPES[schema["$ref"].rsplit("/", 1)[-1]])
        return {key: expand_input_shape(value) for key, value in schema.items()}
    if isinstance(schema, list):
        return [expand_input_shape(value) for value in schema]
    return schema


class ScopeContractError(ValueError):
    """/** 工具范围声明的开发期错误 */"""

    def __init__(self, tool, reasons):
        """/** @param tool 工具标识 @param reasons 声明问题 @return 定位到工具的维护诊断 */"""
        self.tool = tool
        super().__init__("TOOL_SCOPE_INVALID: " + tool + ": " + "; ".join(reasons))


NATIVE_ASSET_OWNERS = {
    "ObjectToolset": ("instance",),
    "BlueprintToolset": ("blueprint", "graph", "node", "nodes", "pin", "inputPin", "outputPin", "component", "commentBox", "eventNode", "dispatcherGraph", "actor"),
    "ControlRigTools": ("control_rig",),
    "ControlRigSequencerEditorLibrary": ("levelSequence", "inSequence", "inTrack", "inSection", "optionalSectionToSet"),
    "StateTreeToolset": ("state_tree",),
    "BehaviorTreeToolset": ("behaviorTree", "blackboard", "node", "owner", "parent", "child", "subnode"),
    "EnvironmentQueryToolset": ("query", "option", "test"),
    "PhysicsAssetToolset": ("physicsAsset", "meshPath"),
    "IKRigToolset": ("iKRig",),
    "IKRigSolverToolset": ("iKRig",),
    "IKRetargeterToolset": ("retargeter",),
    "IKRetargetOpToolset": ("retargeter",),
    "IKRetargetEvaluationToolset": ("retargeter", "sourceIKRig", "targetIKRig"),
    "SkeletalMeshEditorSubsystem": ("skeletalMesh",),
    "TextureGraphTools": ("graph", "node", "outputNode", "fromNode", "toNode"),
    "SequencerDirectorToolset": ("sequence", "eventSection", "conditionHost"),
    "SequencerAnimMixerTools": ("track",),
    "MovieSceneAnimMixerBakeExtensions": ("track", "controlRig", "animSequence"),
    "MovieSceneRootMotionDecorationExtensions": ("settings", "section", "targetSection"),
    "MovieSceneMixedControlRigEditorLibrary": ("track",),
    "MovieSceneSequenceExtensions": ("sequence", "inSequence"),
    "MovieSceneSectionExtensions": ("section", "channel.section.refPath", "key.channel.section.refPath"),
    "MovieSceneTrackExtensions": ("track", "section"),
    "MovieSceneFolderExtensions": ("folder", "targetFolder", "folderToAdd", "folderToRemove", "inTrack"),
    "MovieSceneBindingExtensions": ("inBinding.sequence.refPath", "trackToRemove"),
    "MovieSceneBindingTagExtensions": ("sequence", "binding.sequence.refPath"),
    "MovieSceneAnimMixerTrackExtensions": ("track",),
    "MovieSceneAnimMixerTargetExtensions": ("track", "section"),
    "MovieSceneAnimMixerLayerExtensions": ("layer",),
    "MovieSceneAnimMixerTransitionExtensions": ("transition",),
    "MovieSceneDecorationContainerExtensions": ("container", "decoration"),
    "MovieSceneConditionExtensions": ("track", "section"),
    "MovieSceneSectionEasingExtensions": ("section",),
    "MovieSceneTimeWarpExtensions": ("section",),
    "MovieScenePropertyTrackExtensions": ("track",),
    "MovieSceneDoubleVectorTrackExtensions": ("track",),
    "MovieSceneFloatVectorTrackExtensions": ("track",),
    "MovieSceneEventTrackExtensions": ("inTrack",),
    "DataflowScriptingSubsystem": ("dataflow", "asset"),
    "DataflowAgentToolset": ("graph", "asset", "node", "fromNode", "toNode"),
    "DeformerGraphScriptingSubsystem": ("deformer",),
    "MaterialToolset": ("material", "materialOrFunction", "expression", "fromExpression", "toExpression"),
    "MaterialInstanceToolset": ("instance",),
    "DataTableToolset": ("dataTable",),
    "CurveTableToolset": ("curveTable",),
    "CurveAtlasToolset": ("atlas", "gradient"),
    "SkeletalMeshToolset": ("mesh",),
    "StaticMeshToolset": ("mesh",),
    "StringTableToolset": ("stringTable",),
    "SoundWaveToolset": ("soundWave",),
    "TextureToolset": ("texture",),
    "UserDefinedEnumToolset": ("enum",),
    "UserDefinedStructToolset": ("struct",),
    "MVVMToolset": ("widgetBlueprint", "viewModel"),
    "WidgetBlueprintEditorSubsystem": ("widgetBlueprint", "animation", "track", "section"),
    "PCGToolset": ("graph", "node", "fromNode", "toNode", "pCGVolume"),
    "PCGSpatialToolset": ("graph",),
    "PCGEditorSubsystem": ("graph", "embeddedGraph", "node", "fromNode", "toNode", "from", "to"),
    "NiagaraToolset_System": ("system", "emitterRef.system.refPath", "moduleRef.system.refPath",
        "rendererRef.system.refPath", "stackInputRef.system.refPath", "moduleLocationRef.system.refPath",
        "newRendererLocation.system.refPath"),
}

NATIVE_DESTINATIONS = {
    ("BlueprintToolset", "CreateMacroLibrary"): ("folderPath", "assetName"),
    ("BlueprintToolset", "CreateFromActor"): ("folderPath", "assetName"),
    ("CurveAtlasToolset", "CreateAtlas"): ("folderPath", "assetName"),
    ("CurveAtlasToolset", "CreateGradient"): ("folderPath", "assetName"),
    ("DataflowAgentToolset", "CreateGraph"): ("path", "name"),
    ("DataflowAgentToolset", "CreateDataflowCompatibleAsset"): ("path", "name"),
    ("DataflowAgentToolset", "CreateDataflowCompatibleAssetFromTemplate"): ("path", "name"),
    ("MVVMToolset", "CreateViewModel"): ("packagePath", "viewModelName"),
    ("NiagaraToolset_System", "CreateNiagaraSystem"): ("assetPath", "assetName"),
    ("PCGEditorSubsystem", "CreateGraph"): ("path", "name"),
    ("PCGToolset", "CreateGraph"): ("path", "name"),
    ("TextureGraphTools", "CreateTextureGraph"): ("folderPath", "assetName"),
}

NATIVE_PACKAGES = {
    ("AssetToolset", "UpdateMetadataTags"): ("assetPath",),
    ("AssetToolset", "AddUserAssetTags"): ("assetPath",),
    ("AssetToolset", "RemoveUserAssetTags"): ("assetPath",),
    ("BehaviorTreeToolset", "CreateBehaviorTree"): ("folderPath.path",),
    ("BehaviorTreeToolset", "CreateBlackboardData"): ("folderPath.path",),
    ("ControlRigTools", "create"): ("path",),
    ("DataflowScriptingSubsystem", "CreateDataflow"): ("assetPath",),
    ("DataflowScriptingSubsystem", "CreateAssetWithDataflow"): ("assetPath",),
    ("DeformerGraphScriptingSubsystem", "CreateDeformer"): ("assetPath",),
    ("EnvironmentQueryToolset", "CreateEnvironmentQuery"): ("folderPath.path",),
    ("NiagaraToolset_Assets", "SetNiagaraScriptDescription"): ("objectPath",),
    ("NiagaraToolset_Blueprint", "ConstructNiagaraBPWrapperFromSystem"): ("newAssetPath",),
    ("NiagaraToolset_Blueprint", "ConstructNiagaraBPWrapperFromComponent"): ("newAssetPath",),
    ("PCGEditorSubsystem", "CollapseNodesToSubgraph"): ("graph", "assetPath"),
}

NATIVE_ACTOR_TARGETS = {
    "ActorToolset": ("actor", "owner", "component", "parent"),
    "GeometryTools": ("component",),
    "NiagaraToolset_Component": ("component", "niagaraComponent"),
    "PrimitiveToolset": ("actor",),
}


def _scope_variants(schema, root, depth=0):
    """/** @param schema 字段类型 @param root 完整参数 @return 可用类型分支 */"""
    if depth >= 16:
        return []
    schema = resolve_schema(schema, root)
    result = [schema]
    if isinstance(schema.get("type"), list):
        result = [{**schema, "type": kind} for kind in schema["type"]]
    for key in ("anyOf", "oneOf", "allOf"):
        for branch in schema.get(key, []):
            result.extend(_scope_variants(branch, root, depth + 1))
    return result


def _scope_field(schema, path):
    root = schema
    for part in path.split("."):
        schema = resolve_schema(schema, root).get("properties", {}).get(part, {})
    return resolve_schema(schema, root)


def _native_asset_scope(definition, name, parameters):
    properties = parameters["properties"]
    route = (definition, name)
    if route in NATIVE_PACKAGES:
        return {"fields": list(NATIVE_PACKAGES[route])}
    if route in {("PCGToolset", "SpawnGraphInstance"), ("PCGEditorSubsystem", "SpawnGraphInstance")}:
        return {"kind": "world"}
    actors = [field for field in NATIVE_ACTOR_TARGETS.get(definition, ()) if field in properties]
    if actors:
        return {"kind": "world", "fields": actors}
    destination = NATIVE_DESTINATIONS.get(route)
    if destination is None and name in {"Create", "CreateMaterial", "CreateFunction",
            "CreateParameterCollection", "CreateWidgetBlueprint", "ImportFile"}:
        if {"folderPath", "assetName"} <= properties.keys():
            if name == "ImportFile" and definition in {"SkeletalMeshToolset", "StaticMeshToolset"}:
                return {"fields": ["folderPath"]}
            destination = ("folderPath", "assetName")
    if destination is not None:
        folder, asset = destination
        if {folder, asset} <= properties.keys():
            properties[asset]["pattern"] = r"^[A-Za-z0-9_]+$"
        return {"join": list(destination)}
    fields = [field for field in NATIVE_ASSET_OWNERS.get(definition, ()) if _scope_field(parameters, field)]
    return {"fields": fields} if fields else {}


def validate_scope_contract(contract):
    """/** @param contract 规范化工具契约 @return 范围声明完成核验 */"""
    scope = contract.get("scope", {})
    root = contract["parameters"]
    properties = root.get("properties", {})
    reasons = []
    if not isinstance(scope, dict):
        raise ScopeContractError(contract["id"], ["scope object required"])
    selectors = set(scope) & {"fields", "rows", "join", "kind"}
    world_fields = selectors == {"kind", "fields"} and scope.get("kind") == "world"
    if scope and ((len(selectors) != 1 and not world_fields) or set(scope) - selectors - {"referencers"}):
        reasons.append("one scope selector required")
    if not selectors and contract["access"] == "write" and contract["world"] != "pie":
        reasons.append("write scope required")
    if "referencers" in scope and type(scope["referencers"]) is not bool:
        reasons.append("referencers boolean required")
    if "kind" in scope and scope["kind"] not in ("world", "session"):
        reasons.append("scope kind must be world or session")
    names = []
    for selector in ("fields", "join"):
        if selector not in scope:
            continue
        fields = scope[selector]
        if not isinstance(fields, list) or not fields or any(not isinstance(name, str) for name in fields):
            reasons.append(selector + " must contain field names")
            continue
        if selector == "join" and len(fields) != 2:
            reasons.append("join requires two fields")
        names.extend(fields)
        for name in fields:
            variants = _scope_variants(_scope_field(root, name), root)
            allowed = {"string"} if selector == "join" else {"string", "array", "object"}
            if not any(value.get("type") in allowed for value in variants):
                reasons.append(name + " requires an asset path type")
    if "rows" in scope:
        rows = scope["rows"]
        if not isinstance(rows, list) or len(rows) != 2 or not isinstance(rows[0], str):
            reasons.append("rows requires an array field and target keys")
        if isinstance(rows, list) and len(rows) == 2 and isinstance(rows[0], str):
            field, keys = rows
            names.append(field)
            keys = [keys] if isinstance(keys, str) else keys
            if not isinstance(keys, list) or not keys or any(not isinstance(key, str) for key in keys):
                reasons.append("rows target keys required")
            if isinstance(keys, list) and keys and all(isinstance(key, str) for key in keys):
                arrays = _scope_variants(properties.get(field, {}), root)
                items = [item for array in arrays if array.get("type") == "array"
                    for item in _scope_variants(array.get("items", {}), root)]
                for key in keys:
                    values = [value for item in items
                        for value in _scope_variants(item.get("properties", {}).get(key, {}), root)]
                    if not any(value.get("type") == "string" for value in values):
                        reasons.append(field + "/items/" + key + " requires an asset path string")
    reasons.extend("unknown field " + name for name in names if not _scope_field(root, name))
    if reasons:
        raise ScopeContractError(contract["id"], reasons)


def compile_contract(contract):
    """/** @param contract\t实际注册描述 @return 用于发现 校验 范围与调用的唯一契约 */"""
    item = copy.deepcopy(contract)
    policy = TOOL_POLICIES.get(item["id"], {})
    item.update(copy.deepcopy(policy))
    item.setdefault("scope", {})
    parameters = item["parameters"]
    properties = parameters.setdefault("properties", {})
    if not item["scope"]:
        if item["access"] == "write":
            item["scope"] = _native_asset_scope(item["definition"], item["name"], parameters)
        if item["id"].startswith(("external.actor.", "external.editor.", "external.light.", "external.level.", "external.layer.")) and item["access"] != "read":
            item["scope"] = {"kind": "world"}
            if "level_path" in properties:
                item["scope"] = {"fields": ["level_path"]}
        if "folder_path" in properties and "asset_name" in properties and item["access"] != "read":
            item["scope"] = {"join": ["folder_path", "asset_name"]}
            if item["name"] == "import_file":
                item["scope"] = {"fields": ["folder_path"]}
        if item["definition"].startswith("BBB") and "asset_path" in properties and item["access"] != "read" and not item.get("action"):
            item["scope"] = {"fields": ["asset_path"]}
        if item.get("action") and "asset_path" in properties and item["access"] != "read":
            item["scope"] = {"fields": ["asset_path"]}
    required = parameters.setdefault("required", [])
    codecs = {}
    shapes = source_inputs(item["definition"]).get(item["name"], {})
    if item["id"] == "object.set_properties":
        shapes = {"values": {"type": "object", "additionalProperties": True}}
    if item["id"] == "data_table.set_rows":
        shapes = {"values": {"type": "object", "additionalProperties": {"type": "object", "additionalProperties": True}}}
    for name, original in list(properties.items()):
        if name.endswith("_json") or name in shapes:
            public = name.removesuffix("_json")
            if name not in shapes:
                raise ValueError("STRUCTURED_CONTRACT_REQUIRED: " + item["id"] + "/" + name)
            field = expand_input_shape(shapes[name])
            if not name.endswith('_json') and original.get('type') == field.get('type'):
                properties[name] = {**original, **field}
                continue
            if "default" in original:
                default = original["default"]
                field["default"] = json.loads(default) if isinstance(default, str) and default else default
                if default == "":
                    field["default"] = [] if field.get("type") == "array" else {}
            properties.pop(name)
            properties[public] = field
            codecs[public] = {"field": name, "encoding": "json"}
            if original.get("default") == "":
                codecs[public]["empty"] = field["default"]
            required = [public if key == name else key for key in required]
            continue
        if original.get("properties", {}).get("refPath") is not None:
            properties[name] = {"type": "string", "minLength": 1}
            if "default" in original:
                properties[name] = {"anyOf": [properties[name], {"type": "null"}], "default": original["default"]}
            codecs[name] = {"field": name, "encoding": "reference"}
        if original.get("items", {}).get("properties", {}).get("refPath") is not None:
            properties[name] = {"type": "array", "items": {"type": "string", "minLength": 1}}
            if "default" in original:
                properties[name]["default"] = original["default"]
            codecs[name] = {"field": name, "encoding": "references"}
        if original.get("default", False) is None and original.get("type") is not None and original.get("type") != "null" and "anyOf" not in properties[name]:
            properties[name] = {"anyOf": [properties[name], {"type": "null"}], "default": None}
    parameters["required"] = [name for name in required if "default" not in properties[name]]
    rules = policy.get("input_rules", {})
    for name, field in rules.get("properties", {}).items():
        properties.setdefault(name, {}).update(copy.deepcopy(field))
    parameters.update({key: copy.deepcopy(value) for key, value in rules.items() if key != "properties"})
    item["codecs"] = codecs
    item["completion"] = {"read": "observed", "write": "verified_save", "pie": "activity"}[item["access"]]
    item["version"] = hashlib.sha256(json.dumps({key: item[key] for key in ("id", "parameters", "access", "world", "scope", "completion")}, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]
    return item


def backend_arguments(contract, arguments):
    """/** @param contract\t唯一契约 @param arguments\t结构化参数 @return 原生传输参数 */"""
    result = copy.deepcopy(arguments)
    for public, codec in contract.get("codecs", {}).items():
        if public in result:
            value = result.pop(public)
            if codec["encoding"] == "reference":
                result[codec["field"]] = {"refPath": object_path(value)} if value is not None else None
            if codec["encoding"] == "references":
                result[codec["field"]] = [{"refPath": object_path(path)} for path in value]
            if codec["encoding"] == "json":
                result[codec["field"]] = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            if "empty" in codec and value == codec["empty"]:
                result[codec["field"]] = ""
    return result


def default_arguments(contract, arguments):
    """/** @param contract\t唯一契约 @param arguments\t显式参数 @return 完整调用参数 */"""
    result = copy.deepcopy(arguments)
    for name, field in contract["parameters"].get("properties", {}).items():
        if name not in result and "default" in field:
            result[name] = copy.deepcopy(field["default"])
    return result
