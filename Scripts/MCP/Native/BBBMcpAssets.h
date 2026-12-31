#pragma once
#include <set>

namespace
{
    using Packages = std::set<std::string>;

    std::string Paths(const Packages& values)
    {
        std::string array = "[";
        for (auto& name : values)
        {
            if (array.size() > 1) array += ",";
            array += Quote(name);
        }
        return array + "]";
    }

    std::string PackageName(const std::string& path)
    {
        if (path != "/Game" && path.rfind("/Game/", 0) != 0) return {};
        if (path.find("/UEDPIE_") != std::string::npos) return {};
        auto value = path.substr(0, path.find_first_of(".:"));
        while (!value.empty() && value.back() == '/') value.pop_back();
        return value;
    }

    void Gather(yyjson_val* data, Packages& targets)
    {
        if (yyjson_is_str(data))
        {
            auto path = PackageName(Text(data));
            if (!path.empty()) targets.insert(path);
            return;
        }
        size_t i, n;
        yyjson_val *item, *key;
        if (yyjson_is_obj(data))
        {
            yyjson_obj_foreach(data, i, n, key, item) Gather(item, targets);
            return;
        }
        yyjson_arr_foreach(data, i, n, item) Gather(item, targets);
    }

    std::string Root(std::string package)
    {
        for (auto& c : package) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
        for (const std::string prefix : {"/game/__externalactors__/", "/game/__externalobjects__/"})
            if (package.rfind(prefix, 0) == 0) return "/game/" + package.substr(prefix.size());
        return package;
    }

    bool Overlap(const Packages& targets, const std::string& path)
    {
        auto key = Root(path) + "/";
        for (auto& target : targets)
        {
            auto prefix = Root(target) + "/";
            if (key.rfind(prefix, 0) == 0 || prefix.rfind(key, 0) == 0) return true;
        }
        return false;
    }

    struct Prepared
    {
        std::string wire, access, world;
        Packages targets;
        bool worldScope = false;

        void Scope(yyjson_val* tool, yyjson_val* args)
        {
            auto* scope = yyjson_obj_get(tool, "scope");
            auto kind = Text(yyjson_obj_get(scope, "kind"));
            auto id = Text(yyjson_obj_get(tool, "id"));
            auto action = Text(yyjson_obj_get(args, "action"));
            auto* properties = yyjson_obj_get(yyjson_obj_get(tool, "parameters"), "properties");
            if ((yyjson_obj_get(properties, "dry_run") && yyjson_is_true(yyjson_obj_get(args, "dry_run"))) ||
                (id == "grip.author_weapon" && (action == "inspect" || action == "audit" || action == "review")) ||
                ((id == "control_rig.capture_attachment_pose" || id == "editor.schedule_pie_actor_function" ||
                    id == "animation.sample_weapon_handling_runtime" || id == "animation.sample_backward_recoil_runtime" ||
                    id == "animation.sample_recoil_runtime") && action == "status") ||
                (Text(yyjson_obj_get(tool, "name")) == "inspect_mass_inspection_population" && yyjson_is_false(yyjson_obj_get(args, "pause_game"))) ||
                (Text(yyjson_obj_get(tool, "name")) == "generate_and_inspect_pcg" && yyjson_is_false(yyjson_obj_get(args, "generate"))))
            {
                access = "read";
                world = id == "grip.author_weapon" ? "editor" : "any";
            }
            if (access == "read" || access == "pie" || world == "pie" || kind == "session") return;
            worldScope = kind == "world";
            auto* rows = yyjson_obj_get(scope, "rows");
            auto* join = yyjson_obj_get(scope, "join");
            auto* fields = yyjson_obj_get(scope, "fields");
            size_t i, n;
            yyjson_val* field;
            if (rows)
            {
                auto* list = yyjson_obj_get(args, yyjson_get_str(yyjson_arr_get_first(rows)));
                auto* keys = yyjson_arr_get(rows, 1);
                if (!yyjson_arr_size(list)) throw Rejection{"ASSET_SCOPE_REQUIRED"};
                yyjson_arr_foreach(list, i, n, field)
                {
                    auto require = [&](yyjson_val* key)
                    {
                        auto target = PackageName(Text(yyjson_obj_get(field, yyjson_get_str(key))));
                        if (target.empty()) throw Rejection{"ASSET_SCOPE_REQUIRED"};
                        targets.insert(target);
                    };
                    if (yyjson_is_str(keys)) require(keys);
                    size_t j, m;
                    yyjson_val* key;
                    yyjson_arr_foreach(keys, j, m, key) require(key);
                }
            }
            if (join)
            {
                auto parent = Text(yyjson_obj_get(args, yyjson_get_str(yyjson_arr_get_first(join))));
                auto child = Text(yyjson_obj_get(args, yyjson_get_str(yyjson_arr_get(join, 1))));
                while (!parent.empty() && parent.back() == '/') parent.pop_back();
                auto name = PackageName(parent + "/" + child);
                if (name.empty() || child.empty()) throw Rejection{"ASSET_SCOPE_REQUIRED"};
                targets.insert(name);
            }
            yyjson_arr_foreach(fields, i, n, field)
            {
                auto path = Text(field);
                yyjson_val* value = args;
                for (size_t offset = 0; ; )
                {
                    auto dot = path.find('.', offset);
                    value = yyjson_obj_get(value, path.substr(offset, dot - offset).c_str());
                    if (dot == std::string::npos) break;
                    offset = dot + 1;
                }
                Packages found;
                Gather(value, found);
                if (found.empty() && path.find('.') != std::string::npos) throw Rejection{"ASSET_SCOPE_REQUIRED"};
                targets.insert(found.begin(), found.end());
            }
            if (targets.empty() && (!worldScope || fields)) throw Rejection{"ASSET_SCOPE_REQUIRED"};
        }
    };
}
