#pragma once

#include <unordered_set>

template<class Object>
class LiveTransformMatch
{
public:
    void Observe(Object candidate)
    {
        if (match && match != candidate) ambiguous = true;
        match = candidate;
    }

    Object Unique() const { return ambiguous ? Object{} : match; }

private:
    Object match{};
    bool ambiguous = false;
};

class LiveTransformIdentity
{
public:
    bool Enabled(unsigned id) const { return rejected.count(id) == 0; }
    void Reject(unsigned id) { rejected.insert(id); }
    void Reset() { rejected.clear(); }

private:
    std::unordered_set<unsigned> rejected;
};
