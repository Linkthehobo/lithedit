lithedit_module(lithedit_server Object
    server_shell.cpp world_classes.cpp stubs.cpp
    "${LITHEDIT_SDK}/iltbaseclass.cpp" "${LITHEDIT_SDK}/ltmodule.cpp")
target_link_libraries(lithedit_server PRIVATE ltmem)
set_target_properties(lithedit_server PROPERTIES SUFFIX ".lto")
