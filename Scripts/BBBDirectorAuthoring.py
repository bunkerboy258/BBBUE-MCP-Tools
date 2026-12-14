import json
import unreal


def _asset(path, cls):
    asset = unreal.load_asset(path) if path.startswith('/Game/_Project/') else None
    if not isinstance(asset, cls):
        raise ValueError('配置资产类型不符 ' + path)
    return asset


def configure(level, definition_path, modules, volumes, build_navigation):
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    if (not level.startswith('/Game/_Project/') or world.get_path_name().split('.')[0] != level
            or unreal.EditorLevelLibrary.get_pie_worlds(False)):
        raise ValueError('需要匹配的编辑器世界')
    subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    actors = subsystem.get_all_level_actors()
    directors = [a for a in actors if isinstance(a, unreal.BBBMonsterDirectorPresentationActor)]
    if len(directors) != 1:
        raise ValueError('当前地图需要唯一导演')
    director = directors[0]
    library = unreal.BBBMonsterDirectorEditorLibrary
    by_label = {a.get_actor_label(): a for a in actors}
    touched = [director]
    director.modify()
    director.set_editor_property('definition', _asset(definition_path, unreal.BBBMonsterDirectorDefinition))
    kinds = {'placed': unreal.BBBMonsterDirectorModuleKind.PLACED_MONSTER,
             'region': unreal.BBBMonsterDirectorModuleKind.REGION, 'trigger': unreal.BBBMonsterDirectorModuleKind.TRIGGER}
    for row in modules:
        label = row['label']
        kind = kinds[row['kind']]
        actor = by_label.get(label)
        if actor is None:
            actor = library.place_director_module(level, kind, unreal.Vector(*row['location']), unreal.Rotator(),
                                                  unreal.Vector(*row['extent']), label)
        if not isinstance(actor, unreal.BBBMonsterDirectorModulePresentationActor) or actor.get_editor_property('kind') != kind:
            raise ValueError('模块类型不符 ' + label)
        by_label[label] = actor
        actor.modify()
        if 'location' in row:
            actor.set_actor_location(unreal.Vector(*row['location']), False, True)
        if 'extent' in row:
            actor.get_editor_property('bounds').set_box_extent(unreal.Vector(*row['extent']))
        if 'monster' in row:
            actor.set_editor_property('monster', _asset(row['monster'], unreal.BBBMonsterDefinition))
        if 'entries' in row:
            entries = []
            for path, weight in row['entries']:
                entry = unreal.BBBMonsterSpawnPoolEntry()
                entry.set_editor_property('definition', _asset(path, unreal.BBBMonsterDefinition))
                entry.set_editor_property('weight', weight)
                entries.append(entry)
            actor.set_editor_property('entries', entries)
        for name in ('event_id', 'count_per_round', 'round_count', 'round_interval', 'alert_on_spawn', 'population_count'):
            if name in row:
                actor.set_editor_property(name, row[name])
        if 'areas' in row:
            binding = json.loads(library.bind_director_trigger(level, actor.get_name(), row['areas']))
            if not binding.get('success') or binding.get('bound_areas') != len(row['areas']):
                raise RuntimeError('触发区域绑定失败 ' + label + ' ' + str(binding))
        touched.append(actor)
    for row in volumes:
        source = by_label[row['source']]
        if not isinstance(source, unreal.NavMeshBoundsVolume):
            raise ValueError('需要已配置刷体的导航范围')
        actor = by_label.get(row['label'])
        if actor is None:
            actor = subsystem.duplicate_actor(source)
            actor.set_actor_label(row['label'])
            by_label[row['label']] = actor
        if not isinstance(actor, unreal.NavMeshBoundsVolume):
            raise ValueError('目标类型不是导航范围')
        actor.modify()
        _, extent = actor.get_actor_bounds(False)
        scale = actor.get_actor_scale3d()
        actor.set_actor_scale3d(unreal.Vector(*(getattr(scale, k) * size / getattr(extent, k)
                                               for k, size in zip(('x', 'y', 'z'), row['extent']))))
        actor.set_actor_location(unreal.Vector(*row['center']), False, True)
        unreal.NavigationSystemV1.get_navigation_system(world).on_navigation_bounds_updated(actor)
        touched.append(actor)
    baked = json.loads(library.bake_level_director(level, director.get_name()))
    if not baked.get('success'):
        raise RuntimeError('导演烘焙失败 ' + str(baked))
    if build_navigation:
        baked['nav_tiles'] = library.build_spawn_navigation(level)
        if baked['nav_tiles'] <= 0:
            raise RuntimeError('重建后没有可用导航瓦片')
        touched.extend(a for a in subsystem.get_all_level_actors() if isinstance(a, unreal.RecastNavMesh))
    if not library.save_layout_actors(level, touched):
        raise RuntimeError('玩法外部包保存失败')
    return json.dumps(baked, ensure_ascii=False)
