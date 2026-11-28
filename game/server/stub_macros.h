#pragma once

#include <cstdlib>
#include <cstring>
#include <new>

#include "iltbaseclass.h"
#include "ltserverobj.h"

#include "ltproperty.h"

void CountStubObject(const char* name);
void LogStubObjects();
void ReadSkyPointer();
void RegisterSkyPointers();

#define LITHEDIT_STUB_CLASS(name) \
    class name : public BaseClass { \
    public: \
        uint32 OnPrecreate(ObjectCreateStruct* data, float source) override { \
            if (source == PRECREATE_WORLDFILE && strcmp(#name, "SkyPointer") == 0) ReadSkyPointer(); \
            return BaseClass::OnPrecreate(data, source); \
        } \
        uint32 OnObjectCreated(float source) override { \
            if (source == OBJECTCREATED_WORLDFILE) CountStubObject(#name); \
            return BaseClass::OnObjectCreated(source); \
        } \
    }; \
    BEGIN_CLASS(name)
#define LITHEDIT_END_STUB_CLASS(name) END_CLASS_DEFAULT(name, BaseClass, nullptr, nullptr)
#define LITHEDIT_END_WORLD_MODEL(name) END_CLASS_DEFAULT_FLAGS(name, BaseClass, nullptr, nullptr, CF_WORLDMODEL)
#define LITHEDIT_PROP_BOOL(name) ADD_BOOLPROP(name, false)
#define LITHEDIT_PROP_LONG(name) ADD_LONGINTPROP(name, 0)
#define LITHEDIT_PROP_REAL(name) ADD_REALPROP(name, 0.0f)
#define LITHEDIT_PROP_STRING(name) ADD_STRINGPROP(name, "")
#define LITHEDIT_PROP_VECTOR(name) ADD_VECTORPROP(name)
#define LITHEDIT_PROP_COLOR(name) ADD_COLORPROP(name, 0, 0, 0)
#define LITHEDIT_PROP_ROTATION(name) ADD_ROTATIONPROP(name)
