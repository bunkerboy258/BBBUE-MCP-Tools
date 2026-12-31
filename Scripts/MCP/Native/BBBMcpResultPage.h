#pragma once

namespace
{
    std::string Summary(yyjson_val* node)
    {
        if (yyjson_is_arr(node)) return "{\"count\":" + std::to_string(yyjson_arr_size(node)) + "}";
        std::string out = "{";
        for (auto name : {"success","status","code","count","total","failed","passed","completed"})
        {
            auto* value = yyjson_obj_get(node, name);
            if (!yyjson_is_bool(value) && !yyjson_is_num(value) && !(yyjson_is_str(value) && yyjson_get_len(value) <= 96)) continue;
            if (out.size() > 1) out += ",";
            out += Quote(name) + ":" + Encode(value);
        }
        for (auto name : {"items","assets","results","errors","samples","exceptions"})
        {
            auto* value = yyjson_obj_get(node, name);
            if (!yyjson_is_arr(value)) continue;
            if (out.size() > 1) out += ",";
            out += Quote(name) + ":" + std::to_string(yyjson_arr_size(value));
        }
        return out + "}";
    }

    /** 在已验证的紧凑 JSON 上按页扫描，仅解码选中字段 */
    template<class Reader>
    class ResultPage
    {
        struct Span
        {
            int start = 0, end = 0;
        };
        Reader& body;
        Span root;
        char buffer[16384];
        int first = -1, last = -1;

        char At(int i)
        {
            if (i < 0 || i >= body.Size()) throw Rejection{"RESULT_INTEGRITY"};
            if (i < first || i >= last)
            {
                first = i;
                last = i + std::min(static_cast<int>(sizeof(buffer)), body.Size() - i);
                body.Fetch(i, last - first, buffer);
            }
            return buffer[i - first];
        }

        int Skip(int start, int end)
        {
            bool string = false;
            int level = 0;
            for (int i = start; i < end; ++i)
            {
                char ch = At(i);
                if (string)
                {
                    if (ch == '\\') ++i;
                    else if (ch == '"') string = false;
                    continue;
                }
                if (ch == '"') string = true;
                if (ch == '[' || ch == '{') ++level;
                if (level == 0 && (ch == ',' || ch == '}' || ch == ']' || ch == ':')) return i;
                if (ch == ']' || ch == '}') --level;
            }
            if (level || string) throw Rejection{"RESULT_INTEGRITY"};
            return end;
        }

        std::string Raw(Span span, int maximum = 131072)
        {
            if (span.end <= span.start) throw Rejection{"RESULT_PATH"};
            auto length = span.end - span.start;
            if (length > maximum) throw Rejection{"RESULT_PAGE_TOO_LARGE"};
            if (span.start >= first && span.end <= last) return std::string(buffer + span.start - first, length);
            std::string out(length, 0);
            body.Fetch(span.start, length, out.data());
            return out;
        }

        template<typename Visitor>
        void Children(Span span, Visitor visit)
        {
            auto kind = At(span.start);
            if (kind != '{' && kind != '[') throw Rejection{"RESULT_PATH"};
            int pos = span.start + 1;
            for (size_t i = 0; pos < span.end - 1; ++i)
            {
                std::string key;
                if (kind == '{')
                {
                    auto end = Skip(pos, span.end);
                    if (At(end) != ':') throw Rejection{"RESULT_INTEGRITY"};
                    auto parsed = Parse(Raw({pos, end}, 4096));
                    key = Text(yyjson_doc_get_root(parsed.get()));
                    pos = end + 1;
                }
                auto stop = Skip(pos, span.end);
                if (stop <= pos || stop >= span.end) throw Rejection{"RESULT_INTEGRITY"};
                if (!visit(i, key, Span{pos, stop})) break;
                pos = stop + 1;
            }
        }

        Span Field(Span object, const std::string& key)
        {
            Span result;
            if (At(object.start) == '{')
            {
                Children(object, [&](size_t, const std::string& name, Span part)
                {
                    if (name != key) return true;
                    result = part;
                    return false;
                });
            }
            return result;
        }

        bool Failed(Span item)
        {
            if (At(item.start) != '{') return false;
            auto success = Field(item, "success");
            if (success.end && Raw(success) == "false") return true;
            auto error = Field(item, "error");
            if (error.end)
            {
                if (error.end - error.start > 5) return true;
                auto message = Raw(error);
                if (message != "false" && message != "null" && message != "\"\"" && message != "0" &&
                    message != "[]" && message != "{}") return true;
            }
            auto state = Field(item, "status");
            return state.end && (Raw(state) == "\"failed\"" || Raw(state) == "\"rejected\"");
        }

    public:
        ResultPage(Reader& stream, yyjson_val* path) : body(stream), root{0, stream.Size()}
        {
            if ((path && !yyjson_is_arr(path)) || yyjson_arr_size(path) > 32) throw Rejection{"RESULT_PATH"};
            size_t i, n;
            yyjson_val* key;
            yyjson_arr_foreach(path, i, n, key)
            {
                Span found;
                if (yyjson_is_str(key)) found = Field(root, Text(key));
                if (yyjson_is_uint(key) && At(root.start) == '[')
                {
                    Children(root, [&](size_t index, const std::string&, Span part)
                    {
                        if (index != yyjson_get_uint(key)) return true;
                        found = part;
                        return false;
                    });
                }
                if (!found.end) throw Rejection{"RESULT_PATH"};
                root = found;
            }
        }

        std::string Reference(const std::vector<std::string>& path, size_t budget)
        {
            for (auto& key : path)
            {
                Span part;
                if (At(root.start) == '[')
                {
                    size_t number = 0;
                    auto end = key.data() + key.size();
                    auto index = std::from_chars(key.data(), end, number);
                    if (index.ec != std::errc() || index.ptr != end) throw Rejection{"RESULT_PATH"};
                    Children(root, [&](size_t i, const std::string&, Span child)
                    {
                        if (number != i) return true;
                        part = child;
                        return false;
                    });
                }
                else part = Field(root, key);
                if (!part.end) throw Rejection{"RESULT_PATH"};
                root = part;
            }
            if (static_cast<size_t>(root.end - root.start) > budget) throw Rejection{"ARGUMENT_TOO_LARGE"};
            return Raw(root, static_cast<int>(budget));
        }

        void Select() { body.Slice(root.start, root.end); }

        std::string Scalar(const std::string& name)
        {
            auto value = Field(root, name);
            if (!value.end) return {};
            if (value.end - value.start > 4096) return "true";
            return Raw(value);
        }

        std::string Envelope()
        {
            auto result = Field(root, "result");
            if (!result.end) throw Rejection{"UE_CALL_FAILED"};
            root = result;
            if (Scalar("isError") == "true") throw Rejection{"UE_CALL_FAILED"};
            auto payload = Field(root, "structuredContent");
            if (!payload.end)
            {
                auto content = Field(root, "content");
                if (!content.end || At(content.start) != '[') throw Rejection{"HOST_RESPONSE_INVALID"};
                Children(content, [&](size_t, const std::string&, Span part)
                {
                    payload = Field(part, "text");
                    return false;
                });
            }
            if (!payload.end) throw Rejection{"HOST_RESPONSE_INVALID"};
            root = payload;
            return At(root.start) == '"' ? "text" : "json";
        }

        bool Unwrap()
        {
            auto value = Field(root, "returnValue");
            if (value.end) root = value;
            return value.end || At(root.start) == '"';
        }

        std::pair<int,int> Bounds() const { return {root.start, root.end}; }

        std::string Statistics()
        {
            auto count = [&](Span array)
            {
                size_t n = 0;
                Children(array, [&](size_t, const std::string&, Span) { ++n; return true; });
                return std::to_string(n);
            };
            if (At(root.start) == '[') return "{\"count\":" + count(root) + "}";
            if (At(root.start) != '{') return "{}";
            std::string result = "{";
            Children(root, [&](size_t, const std::string& key, Span value)
            {
                std::string encoded;
                if (key == "success" || key == "status" || key == "code" || key == "count" || key == "total" ||
                    key == "failed" || key == "passed" || key == "completed")
                {
                    if (value.end - value.start <= 98 && At(value.start) != '[' && At(value.start) != '{') encoded = Raw(value);
                }
                if ((key == "items" || key == "assets" || key == "results" || key == "errors" || key == "samples" ||
                    key == "exceptions") && At(value.start) == '[') encoded = count(value);
                if (!encoded.empty())
                {
                    if (result.size() > 1) result += ",";
                    result += Quote(key) + ":" + encoded;
                }
                return true;
            });
            return result + "}";
        }

        std::string Page(const std::string& view, yyjson_val* args)
        {
            if (view == "summary")
            {
                return Statistics();
            }
            auto* skip = yyjson_obj_get(args, "offset");
            auto* size = yyjson_obj_get(args, "limit");
            auto* fields = yyjson_obj_get(args, "fields");
            if ((view != "items" && view != "exceptions") || (skip && !yyjson_is_uint(skip)) ||
                (size && (!yyjson_is_uint(size) || !yyjson_get_uint(size) || yyjson_get_uint(size) > 256)) ||
                (fields && (!yyjson_is_arr(fields) || yyjson_arr_size(fields) > 64))) throw Rejection{"ARGUMENT_INVALID"};
            auto offset = yyjson_get_uint(skip);
            auto limit = size ? yyjson_get_uint(size) : 20;
            bool filter = view == "exceptions";
            Span rows = root;
            if (filter)
            {
                auto errors = Field(root, "exceptions");
                if (!errors.end) errors = Field(root, "errors");
                if (errors.end)
                {
                    rows = errors;
                    filter = false;
                }
            }
            if (At(rows.start) == '{')
            {
                for (auto name : {"items", "results", "assets"})
                {
                    auto collection = Field(rows, name);
                    if (!collection.end) continue;
                    rows = collection;
                    break;
                }
            }
            size_t total = 0;
            std::string out = "[";
            auto collect = [&](size_t, const std::string&, Span part)
            {
                if (filter && !Failed(part)) return true;
                auto index = total++;
                if (index < offset || index - offset >= limit) return true;
                if (out.size() > 1) out += ",";
                if (yyjson_arr_size(fields))
                {
                    if (At(part.start) != '{') throw Rejection{"RESULT_FIELDS"};
                    out += "{";
                    size_t i, n;
                    yyjson_val* key;
                    yyjson_arr_foreach(fields, i, n, key)
                    {
                        if (!yyjson_is_str(key)) throw Rejection{"RESULT_FIELDS"};
                        auto value = Field(part, Text(key));
                        if (!value.end) continue;
                        if (out.back() != '{') out += ",";
                        out += Encode(key) + ":" + Raw(value);
                        if (out.size() > 131072) throw Rejection{"RESULT_PAGE_TOO_LARGE"};
                    }
                    out += "}";
                }
                else out += Raw(part);
                if (out.size() > 131072) throw Rejection{"RESULT_PAGE_TOO_LARGE"};
                return true;
            };
            if (At(rows.start) == '[') Children(rows, collect);
            else if (At(rows.start) == '{') collect(0, "", rows);
            else throw Rejection{"RESULT_COLLECTION_REQUIRED"};
            return "{\"total\":" + std::to_string(total) + ",\"offset\":" + std::to_string(offset) + ",\"items\":" + out + "]}";
        }
    };
}
