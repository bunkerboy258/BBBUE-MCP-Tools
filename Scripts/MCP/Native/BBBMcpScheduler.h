#pragma once
#include <condition_variable>
#include "BBBMcpArguments.h"
#include "BBBMcpSave.h"
#include "BBBMcpProperties.h"
#include "BBBMcpRuntime.h"
#include "BBBMcpPipeline.h"

namespace
{
    class Scheduler
    {
        State& state;
        sqlite3* db;
        Catalog& catalog;
        Host& host;
        Events& events;
        Runtime runtime{state,host,events};
        Dialogs dialogs;
        std::string draining;
        std::condition_variable wake;
        std::mutex execution;
        bool stopping = false;
        uint64_t viewRevision = 0, collectAt = 0, observeAt = 0, recoverAt = 0;
        std::string signature;
        std::thread worker;

        static bool Matches(const std::string& value, const std::string& pattern)
        {
            if (pattern == "^[A-Za-z0-9_]+$")
                return !value.empty() && value.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_") == std::string::npos;
            if (pattern == "^[0-9a-fA-F]{64}$")
                return value.size() == 64 && value.find_first_not_of("abcdefABCDEF0123456789") == std::string::npos;
            if (pattern != "^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$")
                throw Rejection{"SCHEMA_UNSUPPORTED"};
            if (value.size() != 36) return false;
            for (size_t i = 0; i < value.size(); ++i)
            {
                bool separator = i == 8 || i == 13 || i == 18 || i == 23;
                if (separator ? value[i] != '-' : !std::isxdigit(static_cast<unsigned char>(value[i]))) return false;
            }
            return true;
        }

        static void Check(yyjson_val* input, yyjson_val* schema, int depth = 0, const std::string& path = "/args")
        {
            try { CheckValue(input,schema,depth,path); }
            catch (Rejection& error)
            {
                if (error.code == "ARGUMENT_INVALID" && error.field.empty())
                {
                    error.field = path;
                    error.rule = "schema";
                }
                throw;
            }
        }

        static void CheckValue(yyjson_val* input, yyjson_val* schema, int depth, const std::string& path)
        {
            if (depth > 48 || !schema || !input) throw Rejection{"ARGUMENT_INVALID"};
            auto type = Text(yyjson_obj_get(schema, "type"));
            if ((type == "object" && !yyjson_is_obj(input)) || (type == "array" && !yyjson_is_arr(input)) ||
                (type == "integer" && !yyjson_is_int(input)) || (type == "number" && !yyjson_is_num(input)) ||
                (type == "string" && !yyjson_is_str(input)) || (type == "boolean" && !yyjson_is_bool(input)) ||
                (type == "null" && !yyjson_is_null(input)))
                throw Rejection{"ARGUMENT_INVALID",{},true,path,type};
            for (auto* key : {"$ref", "allOf", "not"})
                if (yyjson_obj_get(schema, key)) throw Rejection{"SCHEMA_UNSUPPORTED"};
            if (auto* exact = yyjson_obj_get(schema, "const"))
                if (!yyjson_equals(input,exact)) throw Rejection{"ARGUMENT_INVALID"};
            auto accepts = [&](yyjson_val* test)
            {
                try
                {
                    Check(input,test,depth+1);
                    return true;
                }
                catch (const Rejection& error)
                {
                    if (error.code != "ARGUMENT_INVALID") throw;
                    return false;
                }
            };
            if (auto* condition = yyjson_obj_get(schema, "if"))
            {
                auto* branch = yyjson_obj_get(schema, accepts(condition) ? "then" : "else");
                if (branch) Check(input,branch,depth+1,path);
            }
            auto* options = yyjson_obj_get(schema, "enum");
            size_t i, n;
            yyjson_val *item, *key;
            for (auto name : {"oneOf","anyOf"})
            {
                auto* alternatives = yyjson_obj_get(schema, name);
                if (!alternatives) continue;
                size_t matched = 0;
                yyjson_arr_foreach(alternatives, i, n, item)
                {
                    if (accepts(item)) ++matched;
                    if (matched && name[0] == 'a') break;
                }
                if (matched != 1) throw Rejection{"ARGUMENT_INVALID"};
            }
            if (options)
            {
                bool found = false;
                yyjson_arr_foreach(options, i, n, item) if (Encode(item) == Encode(input)) found = true;
                if (!found) throw Rejection{"ARGUMENT_INVALID"};
            }
            if (yyjson_is_obj(input))
            {
                auto* required = yyjson_obj_get(schema, "required");
                yyjson_arr_foreach(required, i, n, item)
                    if (!yyjson_obj_get(input, yyjson_get_str(item))) throw Rejection{"ARGUMENT_INVALID",{},true,path+"/"+Text(item),"required"};
                auto* props = yyjson_obj_get(schema, "properties");
                auto* extra = yyjson_obj_get(schema, "additionalProperties");
                auto* names = yyjson_obj_get(schema,"propertyNames");
                std::map<std::string, bool> fields;
                yyjson_obj_foreach(input, i, n, key, item)
                {
                    if (yyjson_get_len(key) != strlen(yyjson_get_str(key)) || !fields.emplace(Text(key), true).second)
                        throw Rejection{"ARGUMENT_INVALID"};
                    auto* child = yyjson_obj_get(props, yyjson_get_str(key));
                    if (names) Check(key,names,depth+1);
                    if (child) Check(item, child, depth+1,path+"/"+Text(key));
                    else if (yyjson_is_false(extra)) throw Rejection{"ARGUMENT_INVALID",{},true,path+"/"+Text(key),"unknown"};
                    else if (yyjson_is_obj(extra)) Check(item, extra, depth + 1,path+"/"+Text(key));
                }
            }
            if (yyjson_is_arr(input))
            {
                auto* inner = yyjson_obj_get(schema, "items");
                if (inner) yyjson_arr_foreach(input, i, n, item) Check(item, inner, depth+1,path+"/"+std::to_string(i));
                if (yyjson_is_true(yyjson_obj_get(schema,"uniqueItems")))
                {
                    std::set<std::string> items;
                    yyjson_arr_foreach(input,i,n,item)
                        if (!items.insert(Encode(item)).second) throw Rejection{"ARGUMENT_INVALID"};
                }
            }
            auto range = [&](const char* low, const char* high, double x)
            {
                auto* min = yyjson_obj_get(schema, low);
                auto* max = yyjson_obj_get(schema, high);
                if ((min && x < yyjson_get_num(min)) || (max && x > yyjson_get_num(max))) throw Rejection{"ARGUMENT_INVALID"};
            };
            if (yyjson_is_num(input)) range("minimum","maximum",yyjson_get_num(input));
            if (yyjson_is_obj(input)) range("minProperties","maxProperties",static_cast<double>(yyjson_obj_size(input)));
            if (auto* low = yyjson_obj_get(schema, "exclusiveMinimum"))
                if (yyjson_is_num(input) && yyjson_get_num(input) <= yyjson_get_num(low)) throw Rejection{"ARGUMENT_INVALID"};
            if (yyjson_is_str(input))
            {
                auto value = Text(input);
                auto length = std::count_if(value.begin(), value.end(), [](unsigned char c) { return (c & 192) != 128; });
                range("minLength", "maxLength", static_cast<double>(length));
                auto* pattern = yyjson_obj_get(schema, "pattern");
                if (pattern && !Matches(value, Text(pattern))) throw Rejection{"ARGUMENT_INVALID"};
            }
            if (yyjson_is_arr(input)) range("minItems","maxItems",static_cast<double>(yyjson_arr_size(input)));
        }

        Prepared Prepare(const std::string& name, yyjson_val* args, bool deferred = false)
        {
            auto spec = Parse(catalog.Read("SELECT contract FROM dispatch WHERE id=?1", name));
            auto* tool = yyjson_doc_get_root(spec.get());
            if (!tool) throw Rejection{"TOOL_UNKNOWN"};
            Prepared prepared;
            prepared.access = Text(yyjson_obj_get(tool, "access"));
            prepared.world = Text(yyjson_obj_get(tool, "world"));
            if (prepared.access != "read" && prepared.access != "write" && prepared.access != "pie") throw Rejection{"TOOL_ACCESS"};
            if (deferred) return prepared;
            auto defaults = Parse("{}");
            if (!args) args = yyjson_doc_get_root(defaults.get());
            if (!yyjson_is_obj(args)) throw Rejection{"ARGUMENT_INVALID"};
            auto* schema = yyjson_obj_get(tool, "parameters");
            try { Check(args, schema); }
            catch (Rejection& error)
            {
                error.tool = name;
                throw;
            }
            auto arguments = Encode(args);
            arguments.pop_back();
            auto* props = yyjson_obj_get(schema, "properties");
            size_t i, n;
            yyjson_val *key, *item;
            yyjson_obj_foreach(props, i, n, key, item)
            {
                auto* value = yyjson_obj_get(item, "default");
                if (value && !yyjson_obj_get(args, yyjson_get_str(key)))
                {
                    if (arguments.size() > 1) arguments += ',';
                    arguments += Quote(Text(key)) + ":" + Encode(value);
                }
            }
            auto complete = Parse(arguments + "}");
            prepared.Scope(tool, yyjson_doc_get_root(complete.get()));
            prepared.wire = BackendArguments(tool, yyjson_doc_get_root(complete.get()));
            return prepared;
        }

        std::string Plan(const std::string& owner, yyjson_val* args, std::string& chunk, Prepared& scope)
        {
            auto* list = yyjson_obj_get(args, "operations");
            auto* tool = yyjson_obj_get(args, "tool");
            auto* input = yyjson_obj_get(args, "args");
            if (auto* workflow = yyjson_obj_get(args, "workflow"))
            {
                auto defaults = Parse("{}");
                if (!input) input = yyjson_doc_get_root(defaults.get());
                if (list || tool || !yyjson_is_obj(input)) throw Rejection{"OPERATION_SCHEMA"};
                auto rule = Parse(catalog.Read("SELECT value FROM metadata WHERE name=?1", "workflow." + Text(workflow)));
                auto* spec = yyjson_doc_get_root(rule.get());
                if (!spec) throw Rejection{"WORKFLOW_UNKNOWN"};
                auto name = Text(yyjson_obj_get(spec, "tool"));
                auto field = Text(yyjson_obj_get(spec, "field"));
                auto maximum = yyjson_get_uint(yyjson_obj_get(spec, "maximum"));
                std::string empty;
                References refs(state, owner, empty);
                auto resolved = Parse(refs.Resolve(input));
                auto* values = yyjson_doc_get_root(resolved.get());
                if (yyjson_obj_get(spec, "steps"))
                {
                    Check(values, yyjson_obj_get(spec, "parameters"));
                    auto pipeline = Parse("{\"operations\":" + Pipeline(spec,values) + "}");
                    auto operations = Plan(owner, yyjson_doc_get_root(pipeline.get()), chunk, scope);
                    chunk = ",\"workflow\":" + Encode(workflow);
                    return operations;
                }
                if (Prepare(name, values).access != "read") throw Rejection{"WORKFLOW_REQUIRES_READ"};
                auto count = yyjson_arr_size(yyjson_obj_get(values, field.c_str()));
                if (!count || count > 10000) throw Rejection{"WORKFLOW_TARGET_COUNT"};
                auto samples = std::max<uint64_t>(1, yyjson_get_uint(yyjson_obj_get(values, "sample_count")));
                auto size = std::min(maximum, std::max<uint64_t>(1, 1024 / samples));
                chunk = ",\"chunk\":{\"offset\":0,\"size\":" + std::to_string(size) + ",\"maximum\":" +
                    std::to_string(maximum) + ",\"field\":" + Quote(field) + "}";
                return "[{\"tool\":" + Quote(name) + ",\"arguments\":" + Encode(values) + "}]";
            }
            if (list && (tool || input)) throw Rejection{"OPERATION_SCHEMA"};
            auto single = Parse(list ? "[]" : "[{\"tool\":" + Quote(Text(tool)) +
                ",\"arguments\":" + (input ? Encode(input) : "{}") + "}]");
            if (!list) list = yyjson_doc_get_root(single.get());
            if (yyjson_arr_size(list) < 1 || yyjson_arr_size(list) > 16) throw Rejection{"BATCH_SIZE"};
            std::string empty;
            References refs(state, owner, empty);
            size_t i, n;
            yyjson_val* op;
            yyjson_arr_foreach(list, i, n, op)
            {
                auto* fields = yyjson_obj_get(op, "arguments");
                auto name = Text(yyjson_obj_get(op, "tool"));
                if (name.empty() || !yyjson_is_obj(fields) || yyjson_obj_size(op) != 2u + !!yyjson_obj_get(op,"id"))
                    throw Rejection{"OPERATION_SCHEMA"};
                refs.deferred = false;
                auto resolved = Parse(refs.Resolve(fields));
                Prepared plan;
                try { plan = Prepare(name, yyjson_doc_get_root(resolved.get()), refs.deferred); }
                catch (Rejection& error)
                {
                    if (yyjson_obj_get(args,"operations") && error.field.rfind("/args",0) == 0)
                        error.field = "/operations/" + std::to_string(i) + "/arguments" + error.field.substr(5);
                    throw;
                }
                if (plan.access != "read")
                {
                    scope.access = plan.access;
                    scope.targets.insert(plan.targets.begin(), plan.targets.end());
                }
                refs.Register(op, i, plan.access == "read");
            }
            return Encode(list);
        }

        std::string View(const std::string& owner, const std::string& batch)
        {
            Statement row(db, "SELECT json_extract(payload,'$.status'),json_extract(payload,'$.completed'),"
                "json_extract(payload,'$.code'),json_extract(payload,'$.revision'),json_extract(payload,'$.proof'),"
                "json_extract(payload,'$.coordination'),json_extract(payload,'$.activities') "
                "FROM jobs WHERE owner=?1 AND identity=?2",
                {owner, batch});
            if (!row.Next()) throw Rejection{"BATCH_OWNERSHIP"};
            auto status = row.Value();
            auto revision = row.Value(3);
            if (revision.empty()) revision = "0";
            std::string result = "{\"batch\":" + Quote(batch) + ",\"status\":" + Quote(status) +
                ",\"completed\":" + row.Value(1) + ",\"revision\":" + revision;
            if (!row.Value(6).empty()) result += ",\"owned_activities\":" + row.Value(6);
            if (!row.Value(2).empty()) result += ",\"code\":" + Quote(row.Value(2));
            if (!row.Value(4).empty()) result += ",\"proof\":" + row.Value(4);
            auto coordination = Parse(row.Value(5));
            bool held = !row.Value(5).empty() && Text(yyjson_obj_get(yyjson_doc_get_root(coordination.get()),"phase")) != "released";
            if (held) result += ",\"assets\":" + row.Value(5);
            if (status == "queued" || status == "running")
                return result + ",\"next\":{\"tool\":\"inspect\",\"arguments\":{\"batch\":" + Quote(batch) +
                    ",\"after_revision\":" + revision + ",\"wait_seconds\":30}}}";
            Statement values(db, "SELECT length(o.body),o.digest FROM output_links l JOIN outputs o USING(digest) "
                "WHERE l.kind='jobs' AND l.owner=?1 AND l.identity=?2 ORDER BY l.step", {owner, batch});
            std::vector<std::string> keys;
            uint64_t total = 0;
            while (values.Next())
            {
                total += std::stoull(values.Value());
                keys.push_back(values.Value(1));
            }
            if (total > 32768 || keys.size() > 32)
                result += ",\"result\":" + Quote(batch) + ",\"step_count\":" + std::to_string(keys.size()) + ",\"bytes\":" + std::to_string(total);
            else
            {
                result += ",\"results\":[";
                for (const auto& key : keys)
                {
                    Statement value(db, "SELECT body FROM outputs WHERE digest=?1", {key});
                    if (!value.Next()) throw Rejection{"RESULT_UNAVAILABLE"};
                    auto body = value.Value();
                    if (Digest(body) != key) throw Rejection{"RESULT_INTEGRITY"};
                    if (result.back() != '[') result += ',';
                    result += body;
                }
                result += "]";
            }
            if (held)
                return result + ",\"next\":{\"tool\":\"control\",\"arguments\":{\"action\":\"recover\",\"batch\":" + Quote(batch) + "}}}";
            return result + ",\"next\":null}";
        }

        void FinishRequest(const std::string& owner, const std::string& batch, const std::string& request)
        {
            Statement(db, "UPDATE requests SET outcome=(SELECT json_object('result',json_object('batch',identity,"
                "'status',json_extract(payload,'$.status'),'completed',json_extract(payload,'$.completed'),"
                "'revision',json_extract(payload,'$.revision'),'code',json_extract(payload,'$.code'),'next',NULL),"
                "'result_keys',json_extract(payload,'$.result_keys')) FROM jobs WHERE identity=?2 AND owner=?1),"
                "finished=strftime('%s','now') WHERE owner=?1 AND identity=?3 AND outcome IS NULL",
                {owner, batch, request}).Next();
            if (sqlite3_changes(db) != 1) throw std::runtime_error("REQUEST_STATE");
        }

        bool Conflicts(const std::string& batch, const Packages& targets)
        {
            if (targets.empty()) return false;
            Statement rows(db, "SELECT json_extract(payload,'$.coordination.packages'),json_extract(payload,'$.targets') "
                "FROM jobs WHERE json_extract(payload,'$.environment')='editor' AND identity!=?1 AND ("
                "json_array_length(payload,'$.coordination.packages')>0 OR (json_extract(payload,'$.status')='queued' "
                "AND rowid<(SELECT rowid FROM jobs WHERE identity=?1)))", {batch});
            while (rows.Next())
            {
                for (int i = 0; i < 2; ++i)
                {
                    auto list = Parse(rows.Value(i));
                    Packages other;
                    Gather(yyjson_doc_get_root(list.get()), other);
                    for (auto& path : other)
                        if (Overlap(targets, path)) return true;
                }
            }
            return false;
        }

        void Hold(const std::string& batch, const std::string& instance, const Packages& paths)
        {
            std::lock_guard<std::mutex> guard(state.lock);
            if (Conflicts(batch, paths)) throw Rejection{"ASSET_BUSY"};
            Statement(db, "UPDATE jobs SET payload=json_set(payload,'$.host_instance',?2,'$.coordination',"
                "json_object('phase','executing','packages',json(?3))) WHERE identity=?1 AND json_extract(payload,'$.status')='running'",
                {batch, instance, Paths(paths)}).Next();
            if (!sqlite3_changes(db)) throw Rejection{"BATCH_STATE"};
        }

        std::string Write(const std::string& batch, yyjson_val* spec, yyjson_val* args, Prepared& plan, std::string& proof, bool& dispatched)
        {
            auto name = Text(yyjson_obj_get(spec, "name"));
            auto definition = Text(yyjson_obj_get(spec, "definition"));
            auto before = host.Observe();
            if (before.pie) throw Rejection{"EDITOR_WORLD_REQUIRED"};
            if (before.blocking) throw Rejection{"ACTIVITY_RUNNING"};
            if (plan.worldScope)
            {
                if (before.world.empty()) throw Rejection{"EDITOR_WORLD_REQUIRED"};
                plan.targets.insert(before.world);
            }
            auto tool = Text(yyjson_obj_get(spec, "id"));
            if (yyjson_is_true(yyjson_obj_get(yyjson_obj_get(spec, "scope"), "referencers")))
            {
                ExpandReferences(host,before.instance,plan.targets);
                before = host.Observe(before.instance);
                if (before.pie || before.blocking) throw Rejection{"HOST_BUSY"};
            }
            if (tool.rfind("blueprint.",0) == 0 && yyjson_obj_get(args,"graph_path"))
            {
                auto expected = Text(yyjson_obj_get(args,"expected_snapshot"));
                for (auto field : {"annotations","request"})
                    if (expected.empty()) expected = Text(yyjson_obj_get(yyjson_obj_get(args,field),"expectedSnapshot"));
                if (!expected.empty())
                {
                    auto inspector = Parse(catalog.Read("SELECT contract FROM dispatch WHERE id=?1","blueprint.inspect_blueprint_graph"));
                    auto* item = yyjson_doc_get_root(inspector.get());
                    auto query = "{\"graph_path\":" + Encode(yyjson_obj_get(args,"graph_path")) +
                        ",\"view\":\"overview\",\"node_guids\":[],\"offset\":0,\"limit\":40,\"expected_snapshot\":\"\"}";
                    auto info = Parse(host.Apply(before.instance,Text(yyjson_obj_get(item,"definition")),
                        Text(yyjson_obj_get(item,"name")),query));
                    if (Text(yyjson_obj_get(yyjson_doc_get_root(info.get()),"snapshot")) != expected)
                        throw Rejection{"GRAPH_SNAPSHOT_CHANGED"};
                }
            }
            std::string requested, readback;
            if (tool == "object.set_properties" || (tool == "editor.create_asset_with_factory" && yyjson_obj_size(yyjson_obj_get(args,"factory_properties"))))
            {
                bool setter = tool == "object.set_properties";
                auto key = setter ? "values" : "factory_properties";
                auto instance = ObjectReference(yyjson_obj_get(args,setter ? "instance" : "factory_class_path"));
                auto properties = host.Apply(before.instance,"ObjectToolset","GetPropertySchema","{\"instance\":" + instance + "}");
                auto schema = Parse("{\"type\":\"object\",\"additionalProperties\":false,\"properties\":" + properties + "}");
                auto* raw = yyjson_doc_get_root(schema.get());
                auto publicSchema = Parse(Convert(raw,Conversion::PublicSchema));
                auto* values = yyjson_obj_get(args,key);
                Check(values,yyjson_doc_get_root(publicSchema.get()));
                auto native = Convert(values,Conversion::NativeProperty,raw);
                auto original = Parse(plan.wire);
                auto* fields = yyjson_doc_get_root(original.get());
                auto target = setter ? "values" : "factory_properties_json";
                auto updated = "{" + Quote(target) + ":" + Quote(native);
                yyjson_val *entry,*val;
                size_t i,n;
                yyjson_obj_foreach(fields,i,n,entry,val)
                    if (Text(entry) != target) updated += "," + Encode(entry) + ":" + Encode(val);
                plan.wire = updated + "}";
                if (setter)
                {
                    requested = native;
                    readback = "{\"instance\":" + instance + ",\"properties\":[";
                    yyjson_obj_foreach(values,i,n,entry,val)
                    {
                        if (i) readback += ",";
                        readback += Encode(entry);
                    }
                    readback += "]}";
                }
            }
            Hold(batch, before.instance, plan.targets);
            SaveVerifier verifier(host, before.instance);
            Packages existing;
            for (auto& path : before.dirty)
                if (Overlap(plan.targets, path)) existing.insert(path);
            if (!existing.empty() && name != "save_assets" && name != "resave_assets" && name != "reload_assets_from_disk")
            {
                dispatched = true;
                verifier.Save(existing);
                before = host.Observe(before.instance);
                if (before.pie || before.blocking) throw Rejection{"HOST_BUSY"};
            }
            if (definition.rfind("BBB", 0) != 0 || yyjson_obj_get(spec, "action"))
            {
                if (!plan.targets.empty())
                    host.Apply(before.instance, "BBBMcpTaskToolset", "check_asset_write", "{\"object_paths\":" + Paths(plan.targets) + "}");
            }
            dispatched = true;
            std::string result;
            try { result = host.Apply(before.instance, definition, name, plan.wire); }
            catch (const Rejection& failure)
            {
                if (failure.rejected) dispatched = false;
                if (!failure.recovery.empty() && definition == "BBBAssetMaintenanceToolset" &&
                    (name == "move_assets_batch" || name == "move_assets_preserving_external_actor_references"))
                {
                    std::lock_guard<std::mutex> guard(state.lock);
                    Statement(db, "UPDATE jobs SET payload=json_set(payload,'$.move_recovery',json(?2)) "
                        "WHERE identity=?1", {batch, failure.recovery}).Next();
                }
                throw;
            }
            if (!readback.empty())
            {
                auto reply = Parse(host.Apply(before.instance,"ObjectToolset","GetProperties",readback));
                auto expected = Parse(requested);
                if (!MatchesProperties(yyjson_doc_get_root(expected.get()),yyjson_doc_get_root(reply.get())))
                    throw Rejection{"PROPERTY_READBACK_MISMATCH"};
            }
            auto after = host.Observe(before.instance);
            if (after.pie || after.activities != before.activities) throw Rejection{"ACTIVITY_CHANGED"};
            for (int pass = 0; pass < 3; ++pass)
            {
                Packages dirty;
                for (auto& path : after.dirty)
                {
                    if (before.dirty.count(path) && !Overlap(plan.targets, path)) continue;
                    if (!Overlap(plan.targets, path)) throw Rejection{"UNEXPECTED_DIRTY_PACKAGE"};
                    dirty.insert(path);
                }
                if (dirty.empty()) break;
                verifier.Save(dirty);
                after = host.Observe(before.instance);
            }
            for (auto& path : after.dirty)
                if (Overlap(plan.targets, path)) throw Rejection{"ASSET_READBACK_FAILED"};
            proof = verifier.Proof();
            return result;
        }

        void Execute(const std::string& batch, const std::string& owner, const std::string& operation, const std::string& task, const std::string& request)
        {
            std::string code;
            bool finished = false;
            bool dispatched = false;
            std::string proof, workflow;
            uint64_t step = 0;
            try
            {
                auto input = Parse(operation);
                auto* job = yyjson_doc_get_root(input.get());
                if (Text(yyjson_obj_get(job, "catalog")) != catalog.version) throw Rejection{"TOOLSET_UPDATE_REQUIRED"};
                auto* list = yyjson_obj_get(job, "operations");
                step = yyjson_get_uint(yyjson_obj_get(job, "completed"));
                workflow = Text(yyjson_obj_get(job, "workflow"));
                auto* chunk = yyjson_obj_get(job, "chunk");
                auto* op = yyjson_arr_get(list, chunk ? 0 : step);
                if (!op) throw Rejection{"OPERATION_SCHEMA"};
                auto tool = Text(yyjson_obj_get(op, "tool"));
                auto contract = Parse(catalog.Read("SELECT contract FROM dispatch WHERE id=?1", tool));
                auto* spec = yyjson_doc_get_root(contract.get());
                std::string fields;
                uint64_t offset = 0, size = 0;
                finished = step + 1 == yyjson_arr_size(list);
                if (chunk)
                {
                    auto field = Text(yyjson_obj_get(chunk, "field"));
                    offset = yyjson_get_uint(yyjson_obj_get(chunk, "offset"));
                    size = yyjson_get_uint(yyjson_obj_get(chunk, "size"));
                    auto* values = yyjson_obj_get(op, "arguments");
                    auto* targets = yyjson_obj_get(values, field.c_str());
                    auto count = yyjson_arr_size(targets);
                    if (offset >= count || !size || size > 64) throw Rejection{"WORKFLOW_TARGET_COUNT"};
                    fields = "{";
                    size_t i, n;
                    yyjson_val *key, *val;
                    yyjson_obj_foreach(values, i, n, key, val)
                    {
                        if (val != targets) fields += Encode(key) + ":" + Encode(val) + ",";
                    }
                    fields += Quote(field) + ":[";
                    auto end = std::min(count, offset + size);
                    for (; offset < end; ++offset)
                    {
                        if (fields.back() != '[') fields += ",";
                        fields += Encode(yyjson_arr_get(targets, offset));
                    }
                    fields += "]}";
                    finished = offset == count;
                }
                else
                {
                    std::lock_guard<std::mutex> guard(state.lock);
                    References refs(state, owner, batch);
                    for (size_t i = 0; i < step; ++i) refs.Register(yyjson_arr_get(list, i), i);
                    fields = refs.Resolve(yyjson_obj_get(op, "arguments"));
                }
                auto resolved = Parse(fields);
                auto plan = Prepare(tool, yyjson_doc_get_root(resolved.get()));
                events.Append(tool, "step_start", task, {}, batch);
                auto started = GetTickCount64();
                Payload large(host.Temporary());
                std::string value;
                Packages activities, waiting;
                std::string instance;
                bool session = workflow.rfind("runtime.",0) == 0;
                if (session && step > 0) runtime.Require(batch);
                if (plan.access == "pie" || plan.world == "pie")
                    value = runtime.Invoke(owner,batch,spec,plan,dispatched,activities,waiting,instance);
                else if (tool == "object.list_properties")
                    value = PropertyPage(host,yyjson_doc_get_root(resolved.get()));
                else if (plan.access == "read")
                    value = host.Read(Text(yyjson_obj_get(spec, "definition")), Text(yyjson_obj_get(spec, "name")), plan.wire, plan.world, &large);
                else value = Write(batch, spec, yyjson_doc_get_root(resolved.get()), plan, proof, dispatched);
                if (workflow == "runtime.profile" && step == 2)
                {
                    auto reply = Parse(value);
                    auto status = Text(yyjson_obj_get(yyjson_doc_get_root(reply.get()), "status"));
                    if (status == "warming")
                    {
                        std::lock_guard<std::mutex> guard(state.lock);
                        Statement(db, "UPDATE jobs SET payload=json_set(payload,'$.status','queued','$.retry',"
                            "CAST(strftime('%s','now') AS INTEGER)+1) WHERE identity=?1", {batch}).Next();
                        wake.notify_all();
                        return;
                    }
                    if (status != "requested") throw Rejection{"GPU_CAPTURE_UNVERIFIED"};
                }
                auto elapsed = GetTickCount64() - started;
                std::string digest, summary;
                if (large.Size())
                {
                    digest = large.Hash();
                    summary = ResultPage(large,nullptr).Statistics();
                }
                else
                {
                    auto data = Parse(value);
                    if (!data) throw Rejection{"HOST_RESPONSE_INVALID"};
                    value = value.find("\"refPath\"") == std::string::npos ? Encode(yyjson_doc_get_root(data.get())) :
                        Convert(yyjson_doc_get_root(data.get()),Conversion::PublicValue);
                    digest = Digest(value);
                    summary = Summary(yyjson_doc_get_root(data.get()));
                }
                auto bytes = large.Size() ? static_cast<size_t>(large.Size()) : value.size();
                std::lock_guard<std::mutex> guard(state.lock);
                Transaction commit(db);
                if (!proof.empty())
                    Statement(db, "UPDATE jobs SET payload=json_remove(json_set(payload,'$.proof',json(?2)),'$.coordination') "
                        "WHERE identity=?1", {batch,proof}).Next();
                if (chunk && !finished)
                {
                    Statement other(db, "SELECT 1 FROM jobs WHERE json_extract(payload,'$.environment')='editor' "
                        "AND json_extract(payload,'$.status')='queued' LIMIT 1", {});
                    if (elapsed > 500 || bytes > 1048576 || other.Next()) size = std::max<uint64_t>(1, size / 2);
                    else if (elapsed < 150 && bytes < 524288)
                        size = std::min(yyjson_get_uint(yyjson_obj_get(chunk, "maximum")), size * 2);
                    Statement(db, "UPDATE jobs SET payload=json_set(payload,'$.chunk.offset',CAST(?2 AS INTEGER),"
                        "'$.chunk.size',CAST(?3 AS INTEGER)) WHERE identity=?1",
                        {batch, std::to_string(offset), std::to_string(size)}).Next();
                }
                if (!activities.empty())
                {
                    Statement(db, "UPDATE jobs SET payload=json_set(payload,'$.activities',json(?2),'$.waiting',json(?3),"
                        "'$.host_instance',?4,'$.activity_until',CAST(?5 AS INTEGER)) WHERE identity=?1",
                        {batch,Paths(activities),Paths(waiting),instance,std::to_string(Now()+180)}).Next();
                    if (!waiting.empty()) finished = false;
                }
                if (large.Size()) large.Store(db,digest,summary);
                else Statement(db, "INSERT OR IGNORE INTO outputs VALUES(?1,CAST(?2 AS BLOB),?3)",
                    {digest, value, summary}).Next();
                auto number = std::to_string(step);
                Statement(db, "INSERT INTO output_links VALUES('jobs',?1,?2,CAST(?3 AS INTEGER),?4)", {owner, batch, number, digest}).Next();
                Statement(db, "INSERT INTO output_links VALUES('requests',?1,?2,CAST(?3 AS INTEGER),?4)", {owner, request, number, digest}).Next();
                Statement(db, "UPDATE jobs SET payload=json_set(payload,'$.status',?3,'$.completed',json_extract(payload,'$.completed')+1,"
                    "'$.revision',json_extract(payload,'$.revision')+1,'$.result_keys[#]',?2),updated=strftime('%s','now') WHERE identity=?1",
                    {batch,digest,finished ? "completed" : "queued"}).Next();
                if (finished) FinishRequest(owner, batch, request);
                commit.Commit();
                events.Append(tool, "step_complete", task, {}, batch);
            }
            catch (const Rejection& error) { code = error.code; }
            catch (...) { code = "EXECUTION_UNVERIFIED"; }
            if (!code.empty())
            {
                if (step && workflow.rfind("runtime.",0) == 0)
                {
                    try { runtime.End(batch, workflow == "runtime.profile" && step >= 2 && step <= 4); }
                    catch (...) { code = "PIE_CLEANUP_PENDING"; }
                    dispatched = false;
                }
                std::lock_guard<std::mutex> guard(state.lock);
                Transaction commit(db);
                if ((!step || workflow.rfind("runtime.",0) != 0) && !dispatched && (code == "ASSET_BUSY" || code == "EDITOR_WORLD_REQUIRED" || code == "ACTIVITY_RUNNING" || code == "PIE_OWNED" || code == "EDITOR_SLOW_TASK" || code == "EDITOR_DIALOG_OPEN"))
                {
                    Statement(db, "UPDATE jobs SET payload=json_set(json_remove(payload,'$.coordination'),'$.status','queued',"
                        "'$.code',?2,'$.retry',CAST(strftime('%s','now') AS INTEGER)+1,'$.revision',json_extract(payload,'$.revision')+1) "
                        "WHERE identity=?1", {batch,code}).Next();
                    commit.Commit();
                    events.Append("run", "blocked", task, code, batch);
                    wake.notify_all();
                    return;
                }
                if (dispatched)
                    Statement(db, "UPDATE jobs SET payload=json_set(payload,'$.coordination.phase','fault','$.coordination.code',?2,"
                        "'$.execution','unknown') WHERE identity=?1", {batch,code}).Next();
                else
                    Statement(db, "UPDATE jobs SET payload=json_remove(payload,'$.coordination') WHERE identity=?1", {batch}).Next();
                Statement(db, "UPDATE jobs SET payload=json_set(payload,'$.status','failed','$.code',?2,'$.revision',json_extract(payload,'$.revision')+1),"
                    "updated=strftime('%s','now') WHERE identity=?1", {batch,code}).Next();
                FinishRequest(owner, batch, request);
                commit.Commit();
            }
            if (finished || !code.empty()) events.Append("run", code.empty() ? "batch_complete" : "batch_error", task, code, batch);
            wake.notify_all();
        }

        void ObserveActivities()
        {
            if (GetTickCount64() < observeAt) return;
            observeAt = GetTickCount64() + 250;
            std::unique_lock<std::mutex> guard(state.lock);
            {
                Statement check(db,"SELECT 1 FROM jobs WHERE json_extract(payload,'$.environment')='editor' "
                    "AND json_array_length(payload,'$.activities')>0 LIMIT 1",{});
                if (!check.Next()) return;
            }
            guard.unlock();
            auto current = host.Observe();
            guard.lock();
            Transaction transaction(db);
            Statement jobs(db,"SELECT identity,owner,json_extract(payload,'$.activities'),json_extract(payload,'$.waiting'),"
                "json_extract(payload,'$.host_instance'),json_extract(payload,'$.completed')=json_array_length(payload,'$.operations'),"
                "json_extract(payload,'$.activity_until'),json_extract(payload,'$.request'),json_extract(payload,'$.status') "
                "FROM jobs WHERE json_extract(payload,'$.environment')='editor' AND json_array_length(payload,'$.activities')>0", {});
            while (jobs.Next())
            {
                bool changed = jobs.Value(4) != current.instance;
                auto remaining = [&](int column)
                {
                    Packages values;
                    auto list = Parse(jobs.Value(column));
                    size_t i,n;
                    yyjson_val* item;
                    yyjson_arr_foreach(yyjson_doc_get_root(list.get()),i,n,item)
                        if (!changed && current.activities.count(Text(item))) values.insert(Text(item));
                    return values;
                };
                auto owned = remaining(2);
                auto waiting = remaining(3);
                bool queued = jobs.Value(8) == "queued" && jobs.Value(3) != "[]" && !jobs.Value(3).empty();
                bool timeout = queued && !waiting.empty() && !jobs.Value(6).empty() && Now() >= std::stoll(jobs.Value(6));
                if (!timeout && Paths(owned) == jobs.Value(2)) continue;
                auto id = jobs.Value();
                Statement(db,"UPDATE jobs SET payload=json_set(payload,'$.activities',json(?2),'$.waiting',json(?3),"
                    "'$.revision',json_extract(payload,'$.revision')+1) WHERE identity=?1",
                    {id,Paths(owned),Paths(waiting)}).Next();
                if (queued && (timeout || changed || (waiting.empty() && jobs.Value(5) == "1")))
                {
                    std::string error = changed ? "HOST_IDENTITY_CHANGED" : timeout ? "ACTIVITY_TIMEOUT" : "";
                    Statement(db,"UPDATE jobs SET payload=json_set(payload,'$.status',?2,'$.code',nullif(?3,'')) WHERE identity=?1",
                        {id,error.empty() ? "completed" : "failed",error}).Next();
                    FinishRequest(jobs.Value(1),id,jobs.Value(7));
                    events.Append("run",error.empty() ? "batch_complete" : "batch_error",{},error,id);
                }
            }
            transaction.Commit();
            wake.notify_all();
        }

        void RecoverSave()
        {
            if (GetTickCount64() < recoverAt) return;
            recoverAt = GetTickCount64() + 1000;
            std::string id, owner;
            {
                std::lock_guard<std::mutex> guard(state.lock);
                Statement row(db, "SELECT identity,owner FROM jobs WHERE json_extract(payload,'$.environment')='editor' "
                    "AND json_extract(payload,'$.coordination.phase')='fault' AND json_extract(payload,'$.status')='failed' "
                    "AND json_extract(payload,'$.coordination.code') IN ('SAVE_RESULT_INCOMPLETE','ASSET_READBACK_FAILED',"
                    "'SAVE_READBACK_CHANGED','COMPILE_VALIDATION_FAILED') AND updated<strftime('%s','now')-5 "
                    "AND coalesce(json_extract(payload,'$.retry_save'),0)<=CAST(strftime('%s','now') AS INTEGER) "
                    "AND coalesce(json_extract(payload,'$.retry_count'),0)<4 ORDER BY updated LIMIT 1", {});
                if (!row.Next()) return;
                id = row.Value();
                owner = row.Value(1);
                Statement(db,"UPDATE jobs SET payload=json_set(payload,'$.retry_save',CAST(strftime('%s','now') AS INTEGER)"
                    "+(5 << coalesce(json_extract(payload,'$.retry_count'),0)),'$.retry_count',coalesce(json_extract(payload,'$.retry_count'),0)+1) "
                    "WHERE identity=?1",{id}).Next();
            }
            auto args = Parse("{\"batch\":" + Quote(id) + "}");
            try
            {
                Control(owner,"recover",yyjson_doc_get_root(args.get()),Token());
                events.Append("control","complete",{},"SAVE_RECOVERED",id);
            }
            catch (const Rejection& failure) { events.Append("control","blocked",{},failure.code,id); }
        }

        void Loop()
        {
            std::unique_lock<std::mutex> guard(state.lock);
            while (!stopping)
            {
                guard.unlock();
                try
                {
                    RecoverSave();
                    std::lock_guard<std::mutex> active(execution);
                    ObserveActivities();
                    runtime.Tick();
                }
                catch (const Rejection& error) { events.Append("app.StopPIE", "blocked", {}, error.code); }
                catch (...) { events.Append("app.StopPIE", "error", {}, "PIE_LEASE_CHECK_FAILED"); }
                guard.lock();
                if (stopping) return;
                std::string batch, owner, operation, task, request;
                try
                {
                    if (GetTickCount64() >= collectAt)
                    {
                        collectAt = GetTickCount64() + 60000;
                        Statement(db,"DELETE FROM requests WHERE outcome IS NOT NULL AND finished<strftime('%s','now')-3600",{}).Next();
                        Statement(db,"DELETE FROM clients WHERE touched<strftime('%s','now')-86400 "
                            "AND digest NOT IN (SELECT owner FROM jobs) AND digest NOT IN (SELECT owner FROM operators)",{}).Next();
                    }
                    Statement ready(db, "SELECT j.identity,j.owner,j.payload,"
                        "json_extract(o.payload,'$.task'),json_extract(j.payload,'$.request') FROM jobs j JOIN operators o ON j.owner=o.owner "
                        "LEFT JOIN operator_pauses p ON json_extract(o.payload,'$.id')=p.target WHERE json_extract(j.payload,'$.status')='queued' "
                        "AND json_extract(j.payload,'$.environment')='editor' AND json_extract(j.payload,'$.request') IS NOT NULL "
                        "AND json_extract(j.payload,'$.catalog') IS NOT NULL "
                        "AND coalesce(json_array_length(j.payload,'$.waiting'),0)=0 "
                        "AND coalesce(json_extract(j.payload,'$.retry'),0)<=CAST(strftime('%s','now') AS INTEGER) "
                        "AND coalesce(json_extract(p.payload,'$.until'),0)<=CAST(strftime('%s','now') AS INTEGER) "
                        "ORDER BY json_extract(o.payload,'$.level'),j.rowid LIMIT 1", {});
                    if (!ready.Next())
                    {
                        wake.wait_for(guard, std::chrono::seconds(1));
                        continue;
                    }
                    batch = ready.Value();
                    owner = ready.Value(1);
                    operation = ready.Value(2);
                    task = ready.Value(3);
                    request = ready.Value(4);
                    Statement(db, "UPDATE jobs SET payload=json_set(json_remove(payload,'$.code','$.retry'),'$.status','running',"
                        "'$.revision',json_extract(payload,'$.revision')+1) WHERE identity=?1", {batch}).Next();
                }
                catch (...)
                {
                    wake.wait_for(guard, std::chrono::seconds(1));
                    continue;
                }
                guard.unlock();
                try
                {
                    std::lock_guard<std::mutex> active(execution);
                    Execute(batch, owner, operation, task, request);
                }
                catch (...) { events.Append("run", "batch_error", task, "STATE_WRITE_FAILED", batch); }
                guard.lock();
            }
        }

    public:
        Scheduler(State& storage, Catalog& index, Host& editor, Events& journal) :
            state(storage), db(storage.db.get()), catalog(index), host(editor), events(journal)
        {
            Transaction tx(db);
            Statement(db, "UPDATE jobs SET payload=json_set(payload,'$.status','failed','$.code','GATEWAY_RESTARTED',"
                "'$.revision',coalesce(json_extract(payload,'$.revision'),0)+1) WHERE json_extract(payload,'$.environment')='editor' "
                "AND json_extract(payload,'$.status')='running' AND json_extract(payload,'$.request') IS NOT NULL "
                "AND json_extract(payload,'$.catalog') IS NOT NULL", {}).Next();
            Statement(db, "UPDATE jobs SET payload=json_set(payload,'$.coordination.phase','fault','$.execution','unknown',"
                "'$.coordination.code','GATEWAY_RESTARTED') WHERE json_extract(payload,'$.environment')='editor' "
                "AND json_extract(payload,'$.coordination.phase')='executing' AND json_extract(payload,'$.code')='GATEWAY_RESTARTED'", {}).Next();
            Statement pending(db, "SELECT j.owner,j.identity,b.identity FROM jobs j JOIN request_batches b ON "
                "j.identity=b.batch AND j.owner=b.owner JOIN requests r ON r.owner=b.owner AND r.identity=b.identity "
                "WHERE r.outcome IS NULL AND json_extract(j.payload,'$.request')=b.identity "
                "AND json_extract(j.payload,'$.status') IN ('completed','failed','cancelled')", {});
            while (pending.Next()) FinishRequest(pending.Value(), pending.Value(1), pending.Value(2));
            tx.Commit();
            worker = std::thread(&Scheduler::Loop, this);
        }

        ~Scheduler()
        {
            {
                std::lock_guard<std::mutex> guard(state.lock);
                stopping = true;
            }
            wake.notify_all();
            worker.join();
        }

        bool Idle()
        {
            std::lock_guard<std::mutex> guard(state.lock);
            Statement row(db, "SELECT 1 FROM jobs WHERE json_extract(payload,'$.environment')='editor' AND ("
                "json_extract(payload,'$.status') IN ('queued','running') OR json_extract(payload,'$.pie')=1 OR "
                "json_array_length(payload,'$.activities')>0 OR json_array_length(payload,'$.owned_dirty')>0 OR "
                "json_array_length(payload,'$.coordination.packages')>0) LIMIT 1", {});
            return !row.Next();
        }

        std::string Inspect(const std::string& owner, const std::string& batch, double seconds, int64_t after)
        {
            std::unique_lock<std::mutex> guard(state.lock);
            auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(static_cast<int64_t>(seconds * 1000));
            for (;;)
            {
                auto value = View(owner, batch);
                auto detail = Parse(value);
                auto* root = yyjson_doc_get_root(detail.get());
                auto status = Text(yyjson_obj_get(root, "status"));
                if (Text(yyjson_obj_get(root,"code")) == "EDITOR_DIALOG_OPEN") return value;
                bool tracking = yyjson_arr_size(yyjson_obj_get(root,"owned_activities")) && after >= 0;
                if ((!tracking && status != "queued" && status != "running") || std::chrono::steady_clock::now() >= deadline ||
                    (after >= 0 && yyjson_get_sint(yyjson_obj_get(root, "revision")) != after))
                {
                    if (!yyjson_obj_get(root, "owned_activities")) return value;
                    guard.unlock();
                    auto snapshot = Parse(host.Inspect() + "}");
                    auto* identity = yyjson_obj_get(yyjson_doc_get_root(snapshot.get()),"host");
                    return value.substr(0,value.size()-1) + ",\"host\":" + (identity ? Encode(identity) : "{}") + "}";
                }
                wake.wait_until(guard, deadline);
            }
        }

        std::string Overview(const std::string& owner, yyjson_val* args, Operators& operators)
        {
            auto wait = std::clamp(yyjson_get_num(yyjson_obj_get(args, "wait_seconds")), 0.0, 60.0);
            auto deadline = GetTickCount64() + static_cast<uint64_t>(wait * 1000);
            auto* after = yyjson_obj_get(args, "after_revision");
            bool detail = yyjson_is_true(yyjson_obj_get(args, "detail"));
            for (;;)
            {
                auto summary = host.Inspect();
                auto doc = Parse(summary + "}");
                auto* root = yyjson_doc_get_root(doc.get());
                std::string dialog;
                if (detail || yyjson_is_true(yyjson_obj_get(root,"stale")) || yyjson_obj_get(root,"code"))
                {
                    try
                    {
                        auto identity = host.Identity();
                        if (identity.pid)
                        {
                            auto response = Parse(dialogs.Resolve(identity, {}));
                            auto* item = yyjson_obj_get(yyjson_doc_get_root(response.get()),"dialog");
                            if (item) dialog = Encode(item);
                        }
                    }
                    catch (const Rejection&) {}
                }
                auto pie = yyjson_is_true(yyjson_obj_get(root, "pie"));
                auto ready = Text(yyjson_obj_get(root, "status")) == "ready";
                std::string pool;
                if (yyjson_is_true(yyjson_obj_get(args, "operators"))) pool = operators.Pool();
                std::unique_lock<std::mutex> guard(state.lock);
                int queued = 0, running = 0, held = 0;
                Packages owned;
                std::string occupancy = "[", occupant, own, next = "null", changes;
                {
                    Statement rows(db, "SELECT j.identity,j.owner,json_extract(j.payload,'$.status'),"
                        "json_extract(j.payload,'$.coordination'),json_extract(j.payload,'$.pie'),"
                        "json_extract(o.payload,'$.task'),json_extract(j.payload,'$.revision'),json_extract(j.payload,'$.code'),"
                        "json_extract(j.payload,'$.completed'),json_extract(j.payload,'$.activities') FROM jobs j LEFT JOIN operators o ON o.owner=j.owner "
                        "WHERE json_extract(j.payload,'$.environment')='editor' AND (json_extract(j.payload,'$.status') IN ('queued','running') "
                        "OR json_extract(j.payload,'$.pie')=1 OR json_array_length(j.payload,'$.activities')>0 "
                        "OR json_array_length(j.payload,'$.owned_dirty')>0 OR json_array_length(j.payload,'$.coordination.packages')>0) "
                        "ORDER BY j.rowid", {});
                    while (rows.Next())
                    {
                        auto id = rows.Value();
                        auto status = rows.Value(2);
                        bool mine = rows.Value(1) == owner;
                        auto visible = ",\"mine\":" + std::string(mine ? "true" : "false");
                        changes += id + "/" + rows.Value(6) + "/" + status;
                        if (status == "queued") ++queued;
                        if (status == "running") ++running;
                        bool session = rows.Value(4) == "1" && pie;
                        if (status == "running" || (session && occupant.empty()))
                            occupant = "{\"batch\":" + Quote(id) + ",\"label\":" + Quote(rows.Value(5)) +
                                ",\"status\":" + Quote(status == "running" ? status : "pie") + visible + "}";
                        if (session) summary += ",\"pie_owner\":" + Quote(mine ? "mine" : "other");
                        auto claim = Parse(rows.Value(3));
                        auto* asset = yyjson_doc_get_root(claim.get());
                        auto* paths = yyjson_obj_get(asset, "packages");
                        if (yyjson_arr_size(paths) && (++held <= 8 || detail))
                        {
                            if (occupancy.size() > 1) occupancy += ",";
                            occupancy += "{\"batch\":" + Quote(id) + visible + ",\"phase\":" + Quote(Text(yyjson_obj_get(asset,"phase"))) +
                                ",\"count\":" + std::to_string(yyjson_arr_size(paths)) + ",\"packages\":[";
                            for (size_t i = 0; i < yyjson_arr_size(paths) && (i < 8 || detail); ++i)
                            {
                                if (i) occupancy += ",";
                                occupancy += Encode(yyjson_arr_get(paths,i));
                            }
                            occupancy += "]}";
                        }
                        if (!mine) continue;
                        auto active = Parse(rows.Value(9));
                        size_t a,b;
                        yyjson_val* item;
                        yyjson_arr_foreach(yyjson_doc_get_root(active.get()),a,b,item) owned.insert(Text(item));
                        own = "{\"batch\":" + Quote(id) + ",\"status\":" + Quote(status) + ",\"completed\":" +
                            (rows.Value(8).empty() ? "0" : rows.Value(8)) + (rows.Value(7).empty() ? "" : ",\"code\":" + Quote(rows.Value(7))) + "}";
                        if (status == "queued" || status == "running")
                            next = "{\"tool\":\"inspect\",\"arguments\":{\"batch\":" + Quote(id) +
                                ",\"after_revision\":" + (rows.Value(6).empty() ? "0" : rows.Value(6)) + ",\"wait_seconds\":30}}";
                        if (Text(yyjson_obj_get(asset,"phase")) == "fault")
                            next = "{\"tool\":\"control\",\"arguments\":{\"action\":\"recover\",\"batch\":" + Quote(id) + "}}";
                    }
                }
                if (pie && occupant.empty()) occupant = "{\"status\":\"pie\",\"source\":\"editor\",\"mine\":false}";
                if (!dialog.empty())
                {
                    ready = false;
                    summary += ",\"dialog\":" + dialog;
                    next = "{\"tool\":\"control\",\"arguments\":{\"action\":\"inspect_dialog\"}}";
                }
                auto current = Digest(Encode(root) + changes + dialog);
                if (current != signature)
                {
                    signature = current;
                    ++viewRevision;
                }
                auto now = GetTickCount64();
                if (after && yyjson_get_uint(after) == viewRevision && now < deadline)
                {
                    wake.wait_for(guard, std::chrono::milliseconds(std::min<uint64_t>(500,deadline-now)));
                    continue;
                }
                summary += ",\"service\":\"ready\",\"revision\":" + std::to_string(viewRevision) + ",\"queued\":" + std::to_string(queued) +
                    ",\"running\":" + std::to_string(running) + ",\"asset_occupancy\":" + occupancy + "],\"asset_occupancy_count\":" +
                    std::to_string(held) + ",\"owned_activities\":" + Paths(owned) + ",\"available\":[\"prepare\",\"inspect\"";
                if (ready && !running && !pie && !yyjson_get_uint(yyjson_obj_get(root,"activities"))) summary += ",\"edit\"";
                summary += "],\"next\":" + next;
                if (!pool.empty()) summary += ",\"operators\":" + pool;
                if (!own.empty()) summary += ",\"batch\":" + own;
                if (!occupant.empty()) summary += ",\"occupant\":" + occupant;
                return summary + "}";
            }
        }

        std::string Replay(const std::string& owner, yyjson_val* args, const std::string& request)
        {
            std::lock_guard<std::mutex> guard(state.lock);
            Statement saved(db, "SELECT r.fingerprint,b.batch FROM requests r LEFT JOIN request_batches b USING(owner,identity) "
                "WHERE r.owner=?1 AND r.identity=?2", {owner,request});
            if (!saved.Next()) return {};
            if (saved.Value() != Digest("run" + Encode(args))) throw Rejection{"REQUEST_ID_REUSED"};
            if (saved.Value(1).empty()) throw Rejection{"EXECUTION_UNVERIFIED"};
            return View(owner, saved.Value(1));
        }

        std::string HostControl(const std::string& owner, const std::string& action, yyjson_val* args, const std::string& request)
        {
            auto identity = host.Identity();
            if (!identity.pid) throw Rejection{"EDITOR_OFFLINE"};
            if (action == "inspect_dialog") return dialogs.Resolve(identity, {});
            auto target = std::to_string(identity.pid) + ":" + identity.created;
            auto fingerprint = Digest(action + Encode(args));
            std::unique_lock<std::mutex> guard(state.lock);
            {
                Statement previous(db, "SELECT fingerprint,json_extract(outcome,'$.result') FROM requests WHERE owner=?1 AND identity=?2",
                    {owner,request});
                if (previous.Next())
                {
                    if (previous.Value() != fingerprint) throw Rejection{"REQUEST_ID_REUSED"};
                    if (previous.Value(1).empty()) throw Rejection{"EXECUTION_UNVERIFIED"};
                    return previous.Value(1);
                }
                Statement operatorLevel(db, "SELECT json_extract(payload,'$.level') FROM operators WHERE owner=?1 "
                    "AND json_extract(payload,'$.ended')=0", {owner});
                if (!operatorLevel.Next()) throw Rejection{"OPERATOR_REQUIRED"};
                bool lead = operatorLevel.Value() == "0";
                if (action == "terminate_host")
                {
                    if (!lead) throw Rejection{"OPERATOR_LEVEL_REQUIRED"};
                    if (Text(yyjson_obj_get(args,"host")) != target) throw Rejection{"HOST_IDENTITY_REQUIRED"};
                }
                if (action == "respond_dialog" && !lead)
                {
                    Statement running(db, "SELECT owner FROM jobs WHERE json_extract(payload,'$.environment')='editor' "
                        "AND (json_extract(payload,'$.status')='running' OR json_extract(payload,'$.code')='EDITOR_DIALOG_OPEN') "
                        "ORDER BY json_extract(payload,'$.status')='running' DESC,rowid LIMIT 1", {});
                    if (!running.Next() || running.Value() != owner) throw Rejection{"OPERATOR_LEVEL_REQUIRED"};
                }
                if (action == "shutdown_host")
                {
                    Statement busy(db, "SELECT 1 FROM jobs WHERE json_extract(payload,'$.environment')='editor' AND ("
                        "json_extract(payload,'$.status') IN ('running','queued') OR json_extract(payload,'$.pie')=1 OR "
                        "json_array_length(payload,'$.coordination.packages')>0 OR json_array_length(payload,'$.activities')>0 "
                        "OR json_array_length(payload,'$.owned_dirty')>0) LIMIT 1", {});
                    if (busy.Next() || !draining.empty()) throw Rejection{"HOST_BUSY"};
                }
            }
            Statement(db, "INSERT INTO requests VALUES(?1,?2,?3,NULL,strftime('%s','now'))", {owner,request,fingerprint}).Next();
            if (action == "shutdown_host") draining = target;
            guard.unlock();
            std::string result;
            try
            {
                if (action == "shutdown_host") result = host.Shutdown();
                if (action == "respond_dialog")
                {
                    if (!identity.Exclusive()) throw Rejection{"HOST_HANDOVER_PENDING"};
                    result = dialogs.Resolve(identity, request, Text(yyjson_obj_get(args,"dialog")), Text(yyjson_obj_get(args,"button")));
                }
                if (action == "terminate_host")
                {
#ifdef BBB_MCP_FIXTURE
                    throw Rejection{"FIXTURE_PROCESS_PROTECTED"};
#else
                    std::unique_ptr<void, decltype(&CloseHandle)> handle(OpenProcess(PROCESS_TERMINATE | SYNCHRONIZE |
                        PROCESS_QUERY_LIMITED_INFORMATION, FALSE, identity.pid), CloseHandle);
                    if (!handle || !identity.Live() || WaitForSingleObject(handle.get(), 0) != WAIT_TIMEOUT)
                        throw Rejection{"HOST_IDENTITY_CHANGED"};
                    if (!TerminateProcess(handle.get(), 1)) throw Rejection{"HOST_PROCESS_TERMINATE_FAILED"};
                    if (WaitForSingleObject(handle.get(), 5000) != WAIT_OBJECT_0) throw Rejection{"HOST_PROCESS_EXIT_PENDING"};
                    result = "{\"status\":\"terminated\",\"host\":" + Quote(target) + ",\"process_id\":" +
                        std::to_string(identity.pid) + "}";
#endif
                }
            }
            catch (const Rejection& error)
            {
                guard.lock();
                if (action == "shutdown_host") draining.clear();
                Statement(db, "UPDATE requests SET outcome=json_object('error',json_object('code',?3)),finished=strftime('%s','now') "
                    "WHERE owner=?1 AND identity=?2", {owner,request,error.code}).Next();
                throw;
            }
            guard.lock();
            Statement(db, "UPDATE requests SET outcome=json_object('result',json(?3)),finished=strftime('%s','now') "
                "WHERE owner=?1 AND identity=?2", {owner,request,result}).Next();
            return result;
        }

        std::string Control(const std::string& owner, const std::string& action, yyjson_val* args, const std::string& request)
        {
            auto id = Text(yyjson_obj_get(args, "batch"));
            auto fingerprint = Digest(action + Encode(args));
            std::unique_lock<std::mutex> active(execution, std::defer_lock);
            if (action == "recover" && !active.try_lock()) throw Rejection{"BATCH_ACTIVE"};
            std::unique_lock<std::mutex> guard(state.lock);
            std::string original, status, claim, instance, started, move;
            {
                Statement previous(db, "SELECT fingerprint,json_extract(outcome,'$.result') FROM requests WHERE owner=?1 AND identity=?2",
                    {owner, request});
                if (previous.Next())
                {
                    if (previous.Value() != fingerprint) throw Rejection{"REQUEST_ID_REUSED"};
                    if (previous.Value(1).empty()) throw Rejection{"EXECUTION_UNVERIFIED"};
                    return previous.Value(1);
                }
                Statement job(db, "SELECT owner,json_extract(payload,'$.status'),json_extract(payload,'$.coordination'),"
                    "json_extract(payload,'$.host_instance'),json_extract(payload,'$.request'),json_extract(payload,'$.pie'),json_extract(payload,'$.move_recovery'),json_array_length(payload,'$.activities') FROM jobs "
                    "WHERE identity=?1 AND json_extract(payload,'$.environment')='editor'", {id});
                if (!job.Next()) throw Rejection{"BATCH_OWNERSHIP"};
                if (job.Value(5) == "1" || (!job.Value(7).empty() && job.Value(7) != "0")) throw Rejection{"OWNED_ACTIVITY_PENDING"};
                original = job.Value();
                status = job.Value(1);
                claim = job.Value(2);
                if (!claim.empty())
                {
                    auto record = Parse(claim);
                    if (Text(yyjson_obj_get(yyjson_doc_get_root(record.get()),"phase")) == "released") claim.clear();
                }
                instance = job.Value(3);
                started = job.Value(4);
                move = job.Value(6);
                if (action == "cancel_blocker" || original != owner)
                {
                    if (action != "recover" && action != "cancel_blocker") throw Rejection{"BATCH_OWNERSHIP"};
                    Statement level(db, "SELECT 1 FROM operators WHERE owner=?1 AND json_extract(payload,'$.ended')=0 "
                        "AND json_extract(payload,'$.level')=0", {owner});
                    if (!level.Next()) throw Rejection{"OPERATOR_LEVEL_REQUIRED"};
                }
            }
            if (status == "running") throw Rejection{"BATCH_ACTIVE"};
            std::string answer;
            bool cancelFault = action == "cancel" && status == "failed" && !claim.empty();
            if (cancelFault && !active.try_lock()) throw Rejection{"BATCH_ACTIVE"};
            if ((action == "recover" || cancelFault) && !claim.empty())
            {
                auto detail = Parse(claim);
                auto* evidence = yyjson_doc_get_root(detail.get());
                if (status == "queued" || Text(yyjson_obj_get(evidence, "phase")) != "fault") throw Rejection{"BATCH_ACTIVE"};
                Packages targets;
                Gather(yyjson_obj_get(evidence, "packages"), targets);
                auto code = Text(yyjson_obj_get(evidence, "code"));
                if (!cancelFault && code == "ASSET_MOVE_INCOMPLETE" && move.empty()) throw Rejection{"MOVE_RECOVERY_INVALID"};
                guard.unlock();
                auto current = host.Observe();
                if (current.pie || !current.activities.empty()) throw Rejection{"HOST_BUSY"};
                Packages dirty;
                for (auto& path : current.dirty)
                    if (Overlap(targets, path)) dirty.insert(path);
                if (cancelFault && !dirty.empty()) throw Rejection{"ASSET_SAVE_REQUIRED"};
                if (!dirty.empty() && current.instance != instance) throw Rejection{"HOST_IDENTITY_CHANGED"};
                SaveVerifier verifier(host, current.instance);
                if (!move.empty() && !cancelFault)
                {
                    try { verifier.ResumeMove(move, targets); }
                    catch (const Rejection& failure)
                    {
                        if (!failure.recovery.empty())
                        {
                            guard.lock();
                            Statement(db, "UPDATE jobs SET payload=json_set(payload,'$.move_recovery',json(?2)) "
                                "WHERE identity=?1 AND json_extract(payload,'$.coordination')=?3",
                                {id, failure.recovery, claim}).Next();
                        }
                        throw;
                    }
                }
                else
                {
                    if (!dirty.empty()) verifier.Save(dirty);
                    verifier.Verify(targets);
                }
                auto after = host.Observe(current.instance);
                if (after.pie || !after.activities.empty()) throw Rejection{"HOST_BUSY"};
                for (auto& path : after.dirty)
                    if (Overlap(targets,path)) throw Rejection{"ASSET_READBACK_FAILED"};
                guard.lock();
                Transaction tx(db);
                Statement(db, "UPDATE jobs SET payload=json_remove(json_set(payload,'$.proof',json(?2),'$.revision',"
                    "json_extract(payload,'$.revision')+1),'$.coordination','$.move_recovery','$.owned_dirty','$.uncertain') WHERE identity=?1 AND json_extract(payload,'$.coordination')=?3",
                    {id, verifier.Proof(), claim}).Next();
                if (!sqlite3_changes(db)) throw Rejection{"RECOVERY_CHANGED"};
                if (cancelFault)
                {
                    Statement(db, "UPDATE jobs SET payload=json_set(payload,'$.status','cancelled','$.execution','partial',"
                        "'$.proof.cancelled_recovery',json(?2)) WHERE identity=?1", {id, verifier.Proof()}).Next();
                    answer = "{\"batch\":" + Quote(id) + ",\"status\":\"cancelled\",\"execution\":\"partial\",\"next\":null}";
                }
                else answer = "{\"batch\":" + Quote(id) + ",\"status\":\"recovered\",\"proof\":" + verifier.Proof() +
                    ",\"execution\":\"unknown\",\"next\":null}";
                if (original != owner)
                    Statement(db,"INSERT INTO operator_audit(payload) SELECT json_object('at',strftime('%s','now'),"
                        "'action','takeover_recovery','batch',?1,'actor',json_extract(payload,'$.id')) FROM operators WHERE owner=?2",
                        {id,owner}).Next();
                Statement(db, "INSERT INTO requests VALUES(?1,?2,?3,json_object('result',json(?4)),strftime('%s','now'))",
                    {owner,request,fingerprint,answer}).Next();
                tx.Commit();
                wake.notify_all();
                return answer;
            }
            Transaction tx(db);
            if (action == "cancel" || action == "cancel_blocker")
            {
                if (status != "queued" || !claim.empty()) throw Rejection{"BATCH_ALREADY_DISPATCHED"};
                Statement(db, "UPDATE jobs SET payload=json_set(payload,'$.status','cancelled','$.code','CANCELLED',"
                    "'$.revision',json_extract(payload,'$.revision')+1) WHERE identity=?1", {id}).Next();
                FinishRequest(original, id, started);
                answer = "{\"batch\":" + Quote(id) + ",\"status\":\"cancelled\",\"next\":null}";
            }
            if (action == "close")
            {
                if (status == "queued" || !claim.empty()) throw Rejection{"BATCH_ACTIVE"};
                Statement(db, "DELETE FROM jobs WHERE owner=?1 AND identity=?2", {owner,id}).Next();
                answer = "{\"batch\":" + Quote(id) + ",\"status\":\"closed\",\"next\":null}";
            }
            if (action == "recover")
            {
                if (owner != original) throw Rejection{"BATCH_ALREADY_FINISHED"};
                answer = View(owner,id);
            }
            if (answer.empty()) throw Rejection{"CONTROL_ACTION"};
            Statement(db, "INSERT INTO requests VALUES(?1,?2,?3,json_object('result',json(?4)),strftime('%s','now'))",
                {owner,request,fingerprint,answer}).Next();
            tx.Commit();
            wake.notify_all();
            return answer;
        }

        std::string Run(const std::string& owner, yyjson_val* args, const std::string& request)
        {
            auto fingerprint = Digest("run" + Encode(args));
            std::string batch;
            {
                std::lock_guard<std::mutex> guard(state.lock);
                Transaction tx(db);
                Statement existing(db, "SELECT r.fingerprint,b.batch FROM requests r LEFT JOIN request_batches b USING(owner,identity) "
                    "WHERE r.owner=?1 AND r.identity=?2", {owner, request});
                if (existing.Next())
                {
                    if (existing.Value() != fingerprint) throw Rejection{"REQUEST_ID_REUSED"};
                    batch = existing.Value(1);
                }
                else
                {
                    std::string chunk;
                    if (!draining.empty())
                    {
                        auto current = host.Identity();
                        if (draining == std::to_string(current.pid) + ":" + current.created) throw Rejection{"HOST_DRAINING"};
                        draining.clear();
                    }
                    Prepared scope;
                    scope.access = "read";
                    auto operations = Plan(owner, args, chunk, scope);
                    batch = Token().substr(0,16);
                    auto record = "{\"id\":" + Quote(batch) + ",\"environment\":\"editor\",\"owner\":" + Quote(owner) +
                        ",\"status\":\"queued\",\"access\":" + Quote(scope.access) + ",\"targets\":" + Paths(scope.targets) +
                        ",\"completed\":0,\"revision\":1,\"request\":" + Quote(request) + ",\"catalog\":" + Quote(catalog.version) +
                        ",\"operations\":" + operations + chunk + ",\"result_keys\":[]}";
                    Statement(db, "INSERT INTO jobs VALUES(?1,?2,?3,strftime('%s','now'))", {batch,owner,record}).Next();
                    Statement(db, "INSERT INTO requests VALUES(?1,?2,?3,NULL,strftime('%s','now'))", {owner, request, fingerprint}).Next();
                    Statement(db, "INSERT INTO request_batches VALUES(?1,?2,?3)", {owner, request, batch}).Next();
                }
                tx.Commit();
            }
            wake.notify_all();
            auto* delay = yyjson_obj_get(args,"await_seconds");
            return Inspect(owner,batch,delay ? std::clamp(yyjson_get_num(delay),0.0,10.0) : 2.0,-1);
        }
    };
}
