#pragma once
#include <cmath>

namespace
{
    enum class Conversion { PublicSchema, PublicValue, NativeProperty };

    std::string Convert(yyjson_val* value, Conversion mode, yyjson_val* schema = nullptr, int depth = 0)
    {
        if (depth > 64 || !value) throw Rejection{"PROPERTY_SCHEMA_INVALID"};
        size_t i, n;
        yyjson_val *key, *child;
        auto* properties = yyjson_obj_get(schema, "properties");
        if (mode == Conversion::NativeProperty && yyjson_is_str(value))
        {
            if (yyjson_obj_get(properties,"refPath")) return ObjectReference(value);
            auto* alternatives = yyjson_obj_get(schema,"anyOf");
            yyjson_arr_foreach(alternatives,i,n,child)
                if (yyjson_obj_get(yyjson_obj_get(child,"properties"),"refPath")) return ObjectReference(value);
        }
        if (yyjson_is_obj(value))
        {
            if (mode == Conversion::PublicSchema && yyjson_obj_get(yyjson_obj_get(value,"properties"),"refPath"))
                return R"({"type":"string","format":"unreal-object-path"})";
            if (mode == Conversion::PublicValue && yyjson_obj_size(value) == 1 && yyjson_obj_get(value,"refPath"))
                return Encode(yyjson_obj_get(value,"refPath"));
            std::string result = "{";
            yyjson_obj_foreach(value,i,n,key,child)
            {
                if (i) result += ",";
                result += Encode(key) + ":" + Convert(child,mode,yyjson_obj_get(properties,yyjson_get_str(key)),depth+1);
            }
            return result + "}";
        }
        if (yyjson_is_arr(value))
        {
            std::string result = "[";
            yyjson_arr_foreach(value,i,n,child)
            {
                if (i) result += ",";
                result += Convert(child,mode,yyjson_obj_get(schema,"items"),depth+1);
            }
            return result + "]";
        }
        return Encode(value);
    }

    bool MatchesProperties(yyjson_val* expected, yyjson_val* actual)
    {
        if (!actual || !expected) return false;
        size_t i, n;
        yyjson_val *key, *child;
        if (yyjson_is_obj(expected))
        {
            if (!yyjson_is_obj(actual)) return false;
            yyjson_obj_foreach(expected,i,n,key,child)
                if (!MatchesProperties(child,yyjson_obj_get(actual,yyjson_get_str(key)))) return false;
            return true;
        }
        if (yyjson_is_arr(expected))
        {
            if (!yyjson_is_arr(actual) || yyjson_arr_size(actual) != yyjson_arr_size(expected)) return false;
            yyjson_arr_foreach(expected,i,n,child)
                if (!MatchesProperties(child,yyjson_arr_get(actual,i))) return false;
            return true;
        }
        if (yyjson_is_num(expected) && yyjson_is_num(actual))
        {
            double a = yyjson_get_num(expected), b = yyjson_get_num(actual);
            return std::abs(a - b) <= 1e-6 * std::max({1.,std::abs(a),std::abs(b)});
        }
        return yyjson_equals(expected,actual);
    }

    std::string SearchKey(const std::string& name)
    {
        std::string result;
        for (unsigned char c : name)
            if (c < 128 && std::isalnum(c)) result += static_cast<char>(std::tolower(c));
        return result;
    }

    std::string PropertyPage(Host& host, yyjson_val* args)
    {
        std::string query = "{\"instance\":" + ObjectReference(yyjson_obj_get(args,"instance"));
        for (auto key : {"root", "maxDepth"})
        {
            auto* value = yyjson_obj_get(args,key);
            if (value && !yyjson_is_null(value)) query += "," + Quote(key) + ":" + Encode(value);
        }
        auto response = Parse(host.Read("ObjectToolset","GetPropertySchema",query + "}","any",nullptr));
        auto* schema = yyjson_doc_get_root(response.get());
        if (!yyjson_is_obj(schema)) throw Rejection{"PROPERTY_SCHEMA_INVALID"};
        auto needle = SearchKey(Text(yyjson_obj_get(args,"query")));
        std::map<std::string,std::string> ordered;
        size_t i, n;
        yyjson_val *key, *value;
        yyjson_obj_foreach(schema,i,n,key,value) ordered.emplace(Text(key),Convert(value,Conversion::PublicSchema));
        std::string canonical;
        for (auto& field : ordered) canonical += Quote(field.first) + ":" + field.second + ",";
        auto version = Digest(canonical).substr(0,12);
        auto expected = Text(yyjson_obj_get(args,"expected_version"));
        auto offset = yyjson_get_uint(yyjson_obj_get(args,"offset"));
        if ((offset || !expected.empty()) && expected != version) throw Rejection{"PROPERTY_SCHEMA_CHANGED"};
        auto limit = yyjson_obj_get(args,"limit") ? yyjson_get_uint(yyjson_obj_get(args,"limit")) : 24;
        std::string fields = "{";
        uint64_t total = 0;
        for (auto& field : ordered)
        {
            if (SearchKey(field.first).find(needle) == std::string::npos) continue;
            auto index = total++;
            if (index < offset || index - offset >= limit) continue;
            if (fields.size() > 1) fields += ",";
            fields += Quote(field.first) + ":" + field.second;
        }
        auto result = "{\"properties\":" + fields + "},\"total\":" + std::to_string(total) + ",\"version\":" + Quote(version);
        if (offset + limit < total)
            result += ",\"next_page\":{\"offset\":" + std::to_string(offset + limit) + ",\"expected_version\":" + Quote(version) + "}";
        return result + "}";
    }

    void ExpandReferences(Host& host, const std::string& instance, Packages& targets)
    {
        Packages packages;
        auto root = host.Identity().project.parent_path() / L"Content";
        for (auto& path : targets)
        {
            auto relative = fs::path(Wide(path.substr(6))).relative_path().lexically_normal();
            if (relative.is_absolute() || (!relative.empty() && *relative.begin() == L"..")) throw Rejection{"ASSET_SCOPE_REQUIRED"};
            auto directory = root / relative;
            if (!fs::is_directory(directory))
            {
                packages.insert(path);
                continue;
            }
            if (fs::is_symlink(directory)) throw Rejection{"ASSET_SCOPE_REQUIRED"};
            for (auto& file : fs::recursive_directory_iterator(directory))
            {
                auto extension = file.path().extension();
                if (extension == L".uasset" || extension == L".umap")
                    packages.insert("/Game/" + file.path().lexically_relative(root).replace_extension().generic_u8string());
                if (packages.size() > 5000) throw Rejection{"ASSET_SCOPE_TOO_LARGE"};
            }
        }
        if (packages.size() > 5000) throw Rejection{"ASSET_SCOPE_TOO_LARGE"};
        Packages part;
        for (auto it = packages.begin(); it != packages.end(); ++it)
        {
            part.insert(*it);
            if (part.size() < 128 && std::next(it) != packages.end()) continue;
            auto response = Parse(host.Apply(instance,"BBBAssetMaintenanceToolset","inspect_asset_packages",
                "{\"asset_paths\":" + Paths(part) + ",\"include_soft_referencers\":true}"));
            auto* rows = yyjson_obj_get(yyjson_doc_get_root(response.get()),"packages");
            if (!yyjson_is_arr(rows)) throw Rejection{"REFERENCER_AUDIT_REQUIRED"};
            size_t i,n;
            yyjson_val* item;
            yyjson_arr_foreach(rows,i,n,item)
            {
                Gather(yyjson_obj_get(item,"referencers"),targets);
                Gather(yyjson_obj_get(item,"soft_referencers"),targets);
            }
            part.clear();
        }
    }
}
