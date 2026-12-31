#pragma once

namespace
{
    /** 单监听端口按项目键隔离运行状态 */
    class Router
    {
        struct Project
        {
            std::wstring catalog, state, file;
            std::string host;
            std::shared_ptr<Service> service;
        };

        fs::path manifest;
        unsigned port;
        std::string local, localhost, primary, source, health;
        std::mutex lock;
        std::map<std::string, Project> projects;
        fs::file_time_type modified{};
        uint64_t checkAt = 0;

        void Refresh()
        {
            auto now = GetTickCount64();
            if (now < checkAt) return;
            checkAt = now + 500;
            auto stamp = fs::last_write_time(manifest);
            if (modified == stamp) return;
            if (fs::is_symlink(manifest) || fs::file_size(manifest) > 262144) throw std::runtime_error("MANIFEST_PATH");
            std::ifstream file(manifest, std::ios::binary);
            std::string data(std::istreambuf_iterator<char>(file), {});
            auto doc = Parse(data);
            auto* root = yyjson_doc_get_root(doc.get());
            auto version = Text(yyjson_obj_get(root, "source"));
            auto* entries = yyjson_obj_get(root, "projects");
            if (version.empty() || !yyjson_arr_size(entries) || yyjson_get_uint(yyjson_obj_get(root, "port")) != port)
                throw std::runtime_error("MANIFEST_INVALID");
            std::map<std::string,Project> next;
            std::string first, keys, indexed;
            size_t index, count;
            yyjson_val* item;
            yyjson_arr_foreach(entries, index, count, item)
            {
                auto key = Text(yyjson_obj_get(item, "key"));
                if (key.size() != 16 || key.find_first_not_of("0123456789abcdef") != std::string::npos || next.count(key))
                    throw std::runtime_error("MANIFEST_PROJECT");
                if (!index) first = key;
                auto& project = next[key];
                project.state = Wide(Text(yyjson_obj_get(item, "state")));
                project.catalog = Wide(Text(yyjson_obj_get(item, "catalog")));
                project.file = Wide(Text(yyjson_obj_get(item, "file")));
                if (!fs::path(project.state).is_absolute() || !fs::path(project.catalog).is_absolute() ||
                    (!project.file.empty() && !fs::path(project.file).is_absolute())) throw std::runtime_error("MANIFEST_PATH");
                project.host = Text(yyjson_obj_get(item, "host"));
                auto previous = projects.find(key);
                if (previous != projects.end() && previous->second.service)
                {
                    auto& old = previous->second;
                    if (old.state != project.state || old.file != project.file) throw std::runtime_error("MANIFEST_CHANGED");
                    if (old.catalog == project.catalog && source == version && old.host == project.host) project.service = old.service;
                    else if (old.service.use_count() > 1 || !old.service->Idle()) return;
                }
                if (!keys.empty()) { keys += ","; indexed += ","; }
                const auto& id = project.host;
                indexed += Quote(key) + ":" + (id.empty() ? "null" : Quote(id));
                keys += Quote(key);
            }
            for (auto& [key, old] : projects)
                if (!next.count(key) && old.service) return;
            projects.swap(next);
            primary = first;
            source = version;
            modified = stamp;
            health = "{\"service\":\"BBB-MCP\",\"protocol\":7,\"process_id\":" +
                std::to_string(GetCurrentProcessId()) + ",\"projects\":[" + keys + "],\"default\":" +
                Quote(primary) + ",\"indexed\":{" + indexed + "}" + ",\"source_version\":" + Quote(source) + "}";
        }

    public:
        std::atomic<unsigned> active{0};

        Router(const wchar_t* path, unsigned number) : manifest(path), port(number),
            local("127.0.0.1:" + std::to_string(port)), localhost("localhost:" + std::to_string(port))
        {
            Refresh();
        }

        bool Idle()
        {
            if (active.load() != 0) return false;
            std::lock_guard<std::mutex> guard(lock);
            for (auto& [key, project] : projects)
                if (project.service && !project.service->Idle()) return false;
            return true;
        }

        Reply Dispatch(const Request& request)
        {
            if (request.host != local && request.host != localhost) return {403};
            std::shared_ptr<Service> selected;
            {
                std::lock_guard<std::mutex> guard(lock);
                Refresh();
                if (request.method == "GET" && request.route == "/health") return {200,health};
                auto key = primary;
                if (request.route.rfind("/projects/", 0) == 0)
                {
                    if (request.route.size() < 27 || request.route[26] != '/') return {404};
                    key = request.route.substr(10,16);
                }
                auto found = projects.find(key);
                if (found == projects.end()) return {404};
                auto& project = found->second;
                if (!project.service)
                {
                    project.service = std::make_shared<Service>(project.catalog.c_str(), project.state.c_str(),
                        project.file.c_str(), key, source, project.host);
                }
                selected = project.service;
            }
            return selected->Dispatch(request);
        }

        void Handle(SOCKET raw);
    };
}
