#include "stub_macros.h"

namespace lithedit
{
#include "stub_classes.gen.inc"
}

#include <cstdio>
#include <map>
#include <string>

namespace {
std::map<std::string, unsigned> counts;
}

void CountStubObject(const char* name)
{
    ++counts[name];
}

void LogStubObjects()
{
    unsigned total = 0;
    for (const auto& entry : counts)
    {
        fprintf(stderr, "lithedit: objects %s %u\n", entry.first.c_str(), entry.second);
        total += entry.second;
    }
    fprintf(stderr, "lithedit: objects total %u\n", total);
    counts.clear();
}
