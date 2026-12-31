#pragma once

namespace
{
    std::string ObjectReference(yyjson_val* node)
    {
        if (yyjson_is_null(node)) return "null";
        if (!yyjson_is_str(node)) throw Rejection{"ARGUMENT_INVALID"};
        auto path = Text(node);
        if ((path.rfind("/Game/", 0) == 0 || path.rfind("/Engine/", 0) == 0) &&
            path.find_first_of(".:") == std::string::npos)
        {
            path += "." + path.substr(path.rfind('/') + 1);
        }
        return "{\"refPath\":" + Quote(path) + "}";
    }

    std::string BackendArguments(yyjson_val* spec, yyjson_val* args)
    {
        auto* action = yyjson_obj_get(spec, "action");
        if (yyjson_is_str(action))
        {
            return "{\"action\":" + Encode(action) + ",\"params_json\":" + Quote(Encode(args)) + "}";
        }
        auto* codecs = yyjson_obj_get(spec, "codecs");
        if (!yyjson_obj_size(codecs)) return Encode(args);
        std::string result = "{";
        size_t i, count;
        yyjson_val *key, *value;
        yyjson_obj_foreach(args, i, count, key, value)
        {
            auto* codec = yyjson_obj_get(codecs, yyjson_get_str(key));
            if (i) result += ",";
            if (!codec)
            {
                result += Encode(key) + ":" + Encode(value);
                continue;
            }
            result += Encode(yyjson_obj_get(codec, "field")) + ":";
            auto kind = Text(yyjson_obj_get(codec, "encoding"));
            auto* empty = yyjson_obj_get(codec, "empty");
            if (empty && yyjson_equals(value, empty))
            {
                result += "\"\"";
                continue;
            }
            if (kind == "json")
            {
                result += Quote(Encode(value));
                continue;
            }
            if (kind == "reference")
            {
                result += ObjectReference(value);
                continue;
            }
            if (kind != "references" || !yyjson_is_arr(value)) throw Rejection{"ARGUMENT_INVALID"};
            result += "[";
            size_t j, n;
            yyjson_val* entry;
            yyjson_arr_foreach(value, j, n, entry)
            {
                if (j) result += ",";
                result += ObjectReference(entry);
            }
            result += "]";
        }
        return result + "}";
    }

    /** 所有取值均使用当前客户端的结果索引，引用值只展开一层 */
    class References
    {
        State& state;
        const std::string& owner;
        const std::string& batch;
        std::map<std::string, size_t> names;
        std::set<size_t> writes;
        size_t expanded = 0;

        std::string Lookup(yyjson_val* input)
        {
            auto* local = yyjson_obj_get(input, "$ref");
            std::string source;
            size_t step = 0;
            std::vector<std::string> path;
            if (local)
            {
                auto text = Text(local);
                auto end = text.find('.');
                auto found = names.find(text.substr(0, end));
                if (found == names.end()) throw Rejection{"EARLIER_STEP_REQUIRED"};
                source = batch;
                step = found->second;
                if (writes.count(step)) throw Rejection{"REFERENCE_REQUIRES_READ"};
                while (end != std::string::npos)
                {
                    if (path.size() >= 32) throw Rejection{"RESULT_PATH"};
                    auto pos = end + 1;
                    end = text.find('.', pos);
                    path.push_back(text.substr(pos, end - pos));
                }
                if (batch.empty()) return "null";
            }
            else
            {
                source = Text(yyjson_obj_get(input, "$result"));
                auto* index = yyjson_obj_get(input, "step");
                auto* keys = yyjson_obj_get(input, "path");
                if (source.empty() || (index && (!yyjson_is_uint(index) || yyjson_get_uint(index) > INT_MAX)) ||
                    (keys && !yyjson_is_arr(keys)) || yyjson_arr_size(keys) > 32 ||
                    yyjson_obj_size(input) != 1u + !!index + !!keys) throw Rejection{"RESULT_PATH"};
                step = yyjson_get_uint(index);
                size_t i, count;
                yyjson_val* key;
                yyjson_arr_foreach(keys, i, count, key)
                {
                    if (!yyjson_is_str(key) && !yyjson_is_uint(key)) throw Rejection{"RESULT_PATH"};
                    path.push_back(yyjson_is_str(key) ? Text(key) : Encode(key));
                }
            }
            auto stream = state.Stream(owner, source, step);
            if (!stream) throw Rejection{"RESULT_UNAVAILABLE"};
            ResultPage<ResultStream> page(*stream, nullptr);
            auto result = page.Reference(path, 1048576 - expanded);
            expanded += result.size();
            if (expanded > 1048576) throw Rejection{"ARGUMENT_TOO_LARGE"};
            return result;
        }

    public:
        bool deferred = false;
        References(State& storage, const std::string& client, const std::string& job) :
            state(storage), owner(client), batch(job) {}

        void Register(yyjson_val* op, size_t step, bool read = true)
        {
            if (!read) writes.insert(step);
            auto* id = yyjson_obj_get(op, "id");
            if (!id) return;
            auto name = Text(id);
            if (name.empty() || name.size() > 64 || !std::all_of(name.begin(), name.end(), [](unsigned char c)
                { return c >= 128 || std::isalnum(c) || c == '_' || c == '-'; }) || !names.emplace(name, step).second)
                throw Rejection{"STEP_ID_INVALID"};
        }

        std::string Resolve(yyjson_val* node, unsigned depth = 0)
        {
            if (depth > 48) throw Rejection{"ARGUMENT_INVALID"};
            if (!yyjson_is_obj(node) && !yyjson_is_arr(node)) return Encode(node);
            auto* local = yyjson_obj_get(node, "$ref");
            if ((yyjson_obj_size(node) == 1 && yyjson_is_str(local) && Text(local).rfind("#", 0) != 0)
                || yyjson_obj_get(node, "$result"))
            {
                if (local && batch.empty()) deferred = true;
                return Lookup(node);
            }
            size_t i, n;
            yyjson_val *key, *value;
            if (yyjson_is_arr(node))
            {
                std::string result = "[";
                yyjson_arr_foreach(node, i, n, value)
                {
                    if (i) result += ",";
                    result += Resolve(value, depth + 1);
                }
                return result + "]";
            }
            std::string result = "{";
            yyjson_obj_foreach(node, i, n, key, value)
            {
                if (i) result += ",";
                result += Encode(key) + ":" + Resolve(value, depth + 1);
            }
            return result + "}";
        }
    };
}
