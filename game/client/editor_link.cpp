#include "editor_link.h"

#include <condition_variable>
#include <iostream>
#include <mutex>
#include <thread>

struct EditorLink::Queue
{
    std::mutex mutex;
    std::condition_variable space;
    std::vector<std::string> lines;
};

void EditorLink::Start()
{
    queue = std::make_shared<Queue>();
    // The process owns stdin. Keep the queue alive while the read is blocked.
    std::thread([pending = queue] {
        constexpr size_t MaxLine = 1024 * 1024;
        constexpr size_t MaxPending = 128;
        for (;;)
        {
            std::string line;
            bool oversized = false;
            int byte;
            while ((byte = std::cin.get()) != EOF && byte != '\n')
            {
                if (line.size() < MaxLine - 1)
                    line.push_back(static_cast<char>(byte));
                else
                    oversized = true;
            }
            if (byte == EOF && line.empty()) break;
            if (oversized) line = "status-error editor protocol line is too long";
            std::unique_lock<std::mutex> lock(pending->mutex);
            pending->space.wait(lock, [&] { return pending->lines.size() < MaxPending; });
            pending->lines.push_back(std::move(line));
            if (byte == EOF) break;
        }
    }).detach();
}

std::vector<std::string> EditorLink::Drain()
{
    std::vector<std::string> lines;
    std::lock_guard<std::mutex> lock(queue->mutex);
    lines.swap(queue->lines);
    queue->space.notify_one();
    return lines;
}

void EditorLink::Send(const std::string& line) const
{
    std::cout << line << std::endl;
}
