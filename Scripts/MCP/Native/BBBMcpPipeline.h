#pragma once

namespace
{
    /** 目录提供步骤和字段映射，展开后的操作走同一参数、范围与任务检查 */
    std::string Pipeline(yyjson_val* rule, yyjson_val* args)
    {
        auto get = [&](const std::string& field) { return yyjson_obj_get(args, field.c_str()); };
        bool apply = yyjson_is_false(get("dry_run"));
        std::string list = "[";
        size_t i,n;
        yyjson_val* operation;
        yyjson_arr_foreach(yyjson_obj_get(rule,"steps"),i,n,operation)
        {
            auto when = Text(yyjson_obj_get(operation,"when"));
            if (!when.empty() && !(when == "apply" ? apply : get(when) != nullptr)) continue;
            std::string fields = "{";
            auto put = [&](const std::string& field, const std::string& value)
            {
                if (fields.size() > 1) fields += ',';
                fields += Quote(field) + ":" + value;
            };
            auto* fixed = yyjson_obj_get(operation,"fixed");
            size_t j,m;
            yyjson_val *key,*item;
            yyjson_arr_foreach(yyjson_obj_get(operation,"fields"),j,m,item)
            {
                auto field = Text(item);
                if (get(field) && !yyjson_obj_get(fixed, field.c_str())) put(field, Encode(get(field)));
            }
            yyjson_obj_foreach(fixed,j,m,key,item) put(Text(key), Encode(item));
            yyjson_obj_foreach(yyjson_obj_get(operation,"wrap"),j,m,key,item)
            {
                if (Text(item) != "targets")
                {
                    if (!get(Text(item))) throw Rejection{"WORKFLOW_FIELD_REQUIRED"};
                    put(Text(key), "[" + Encode(get(Text(item))) + "]");
                    continue;
                }
                auto folder = Text(get("target_folder"));
                while (!folder.empty() && folder.back() == '/') folder.pop_back();
                std::string targets = "[";
                size_t a,b;
                yyjson_val* path;
                yyjson_arr_foreach(get("source_paths"),a,b,path)
                {
                    auto package = PackageName(Text(path));
                    if (package.empty()) throw Rejection{"ARGUMENT_INVALID"};
                    if (a) targets += ',';
                    targets += Quote(folder + package.substr(package.rfind('/')));
                }
                put(Text(key), targets + "]");
            }
            if (list.size() > 1) list += ',';
            list += "{\"tool\":" + Encode(yyjson_obj_get(operation,"tool")) + ",\"id\":\"s" +
                std::to_string(i) + "\",\"arguments\":" + fields + "}}";
        }
        return list + "]";
    }
}
