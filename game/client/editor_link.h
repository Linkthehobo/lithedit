#pragma once

#include <memory>
#include <string>
#include <vector>

class EditorLink
{
public:
    void Start();
    std::vector<std::string> Drain();
    void Send(const std::string& line) const;

private:
    struct Queue;
    std::shared_ptr<Queue> queue;
};
