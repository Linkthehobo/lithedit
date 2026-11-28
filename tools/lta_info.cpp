#include <cstdio>
#include <fcntl.h>
#include <io.h>
#include "ltafile.h"

int main(int argc, char** argv)
{
    if (argc != 2) {
        std::fputs("Usage: lta_info input.ltc > output.lta\n", stderr);
        return 2;
    }

    CLTAFile input;
    if (!input.Open(argv[1], true, true)) {
        std::fputs("Could not open LTC input\n", stderr);
        return 1;
    }

    if (_setmode(_fileno(stdout), _O_BINARY) == -1)
        return 1;

    uint8 byte;
    while (input.ReadByte(byte)) {
        if (std::putchar(byte) == EOF)
            return 1;
    }
    return std::fflush(stdout) == 0 ? 0 : 1;
}
