#pragma once

namespace
{
    /** 每组资产独立编译、保存并核对回读路径 */
    class SaveVerifier
    {
        Host& host;
        std::string instance;
        Packages saved, compiled;

        struct Entry
        {
            std::string path;
            bool needsCompile;
        };

        std::map<std::string, Entry> Inspect(const Packages& paths, bool status)
        {
            auto result = Parse(host.Apply(instance, "BBBGenericEditorToolset", "inspect_asset_properties",
                "{\"asset_paths\":" + Paths(paths) + ",\"property_names\":" + (status ? "[\"status\"]" : "[]") + "}"));
            auto* items = yyjson_obj_get(yyjson_doc_get_root(result.get()), "assets");
            if (yyjson_arr_size(items) != paths.size()) throw Rejection{"SAVE_READBACK_CHANGED"};
            std::map<std::string, Entry> entries;
            yyjson_val* row;
            size_t i, n;
            yyjson_arr_foreach(items, i, n, row)
            {
                auto path = Text(yyjson_obj_get(row, "assetPath"));
                auto package = PackageName(path);
                if (!paths.count(package) || entries.count(package)) throw Rejection{"SAVE_READBACK_CHANGED"};
                auto type = Text(yyjson_obj_get(row, "classPath"));
                auto dot = type.rfind('.');
                if (dot != std::string::npos) type = type.substr(dot + 1);
                auto* errors = yyjson_obj_get(row, "propertyErrors");
                auto value = Text(yyjson_obj_get(yyjson_obj_get(row, "properties"), "status"));
                bool bp = type == "Blueprint" || type == "AnimBlueprint" || type == "ControlRigBlueprint";
                entries[package] = {path, bp && (yyjson_obj_size(errors) || yyjson_arr_size(errors) ||
                    value.find("BS_UP_TO_DATE") == std::string::npos)};
            }
            return entries;
        }

        void Group(const Packages& paths)
        {
            auto before = Inspect(paths, true);
            Packages changed;
            for (auto& [package, entry] : before)
            {
                if (!entry.needsCompile) continue;
                host.Apply(instance, "BBBMcpTaskToolset", "check_asset_write", "{\"object_paths\":[" + Quote(entry.path) + "]}");
                host.Apply(instance, "BlueprintToolset", "CompileBlueprint", "{\"blueprint\":{\"refPath\":" + Quote(entry.path) + "}}");
                changed.insert(package);
            }
            if (!changed.empty())
            {
                for (auto& entry : Inspect(changed, true))
                    if (entry.second.needsCompile) throw Rejection{"COMPILE_VALIDATION_FAILED"};
                compiled.insert(changed.begin(), changed.end());
            }
            auto report = Parse(host.Apply(instance, "BBBAssetMaintenanceToolset", "resave_assets",
                "{\"asset_paths\":" + Paths(paths) + "}"));
            auto* items = yyjson_obj_get(yyjson_doc_get_root(report.get()), "resaved");
            Packages actual;
            Gather(items, actual);
            if (actual != paths || yyjson_arr_size(items) != paths.size()) throw Rejection{"SAVE_RESULT_INCOMPLETE"};
            auto after = Inspect(paths, false);
            for (auto& [package, entry] : before)
                if (after.at(package).path != entry.path) throw Rejection{"SAVE_READBACK_CHANGED"};
            saved.insert(paths.begin(), paths.end());
        }

    public:
        SaveVerifier(Host& editor, const std::string& identity) : host(editor), instance(identity) {}

        void Save(const Packages& paths)
        {
            Packages part;
            for (auto& path : paths)
            {
                part.insert(path);
                if (part.size() < 128) continue;
                Group(part);
                part.clear();
            }
            if (!part.empty()) Group(part);
            auto current = host.Observe(instance);
            for (auto& path : paths)
                if (current.dirty.count(path)) throw Rejection{"ASSET_READBACK_FAILED"};
        }

        void Verify(const Packages& paths)
        {
            Packages part;
            for (auto it = paths.begin(); it != paths.end(); ++it)
            {
                part.insert(*it);
                if (part.size() < 64 && std::next(it) != paths.end()) continue;
                for (auto& entry : Inspect(part, true))
                    if (entry.second.needsCompile) throw Rejection{"COMPILE_VALIDATION_FAILED"};
                part.clear();
            }
        }

        void ResumeMove(const std::string& report, const Packages& targets)
        {
            auto doc = Parse(report);
            auto* root = yyjson_doc_get_root(doc.get());
            Packages scope;
            Gather(yyjson_obj_get(root, "referencer_packages"), scope);
            yyjson_val* item;
            size_t index, count;
            yyjson_arr_foreach(yyjson_obj_get(root, "assets"), index, count, item)
            {
                for (auto key : {"source", "destination"})
                {
                    auto path = Text(yyjson_obj_get(item,key));
                    if (path.empty() || PackageName(path) != path) throw Rejection{"MOVE_RECOVERY_INVALID"};
                    scope.insert(path);
                }
            }
            if (scope.empty()) throw Rejection{"MOVE_RECOVERY_INVALID"};
            for (auto& path : scope)
                if (!Overlap(targets, path)) throw Rejection{"MOVE_RECOVERY_SCOPE"};
            auto response = Parse(host.Apply(instance, "BBBMcpTaskToolset", "recover_asset_moves",
                "{\"report_json\":" + Quote(report) + "}"));
            auto* result = yyjson_doc_get_root(response.get());
            if (!yyjson_is_true(yyjson_obj_get(result, "success")) ||
                !yyjson_is_true(yyjson_obj_get(yyjson_obj_get(result, "verification"), "success")))
                throw Rejection{"MOVE_RECOVERY_UNVERIFIED"};
        }

        std::string Proof() const
        {
            return "{\"saved\":" + Paths(saved) + ",\"compiled\":" + Paths(compiled) + ",\"readback\":true}";
        }
    };
}
