/* Minimal libmgba driver for tools/test_rom.py. Reads one command per line on
 * stdin and answers with one line on stdout:
 *   run KEYS FRAMES     hold the GBA key mask for FRAMES frames
 *   read WIDTH ADDR     bus read of 1, 2 or 4 bytes
 *   write ADDR VALUE    bus write of one byte
 *   write16 ADDR VALUE  bus write of a halfword (VRAM ignores bytes)
 *   shot PATH           write the screen as a PPM
 *   save | load         snapshot / restore the emulator state (one slot)
 */
#include <mgba/core/core.h>
#include <mgba/core/log.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void Quiet(struct mLogger* logger, int category, enum mLogLevel level, const char* format, va_list args)
{
    (void)logger; (void)category; (void)level; (void)format; (void)args;
}

int main(int argc, char** argv)
{
    static struct mLogger logger = { .log = Quiet };
    static color_t video[256 * 224];
    struct mCore* core;
    void* state = NULL;
    char line[1024];
    unsigned width, height;

    mLogSetDefaultLogger(&logger);
    if (argc != 2 || !(core = mCoreFind(argv[1])) || !core->init(core))
        return 1;
    mCoreInitConfig(core, NULL);
    core->setVideoBuffer(core, video, 256);
    if (!mCoreLoadFile(core, argv[1]))
        return 1;
    core->reset(core);
    core->desiredVideoDimensions(core, &width, &height);
    puts("ready");
    fflush(stdout);

    while (fgets(line, sizeof(line), stdin)) {
        unsigned a = 0, b = 0;
        line[strcspn(line, "\r\n")] = 0;
        if (sscanf(line, "run %u %u", &a, &b) == 2) {
            core->setKeys(core, a);
            while (b--)
                core->runFrame(core);
            puts("ok");
        } else if (sscanf(line, "read %u %u", &a, &b) == 2) {
            uint32_t value = a == 1 ? core->busRead8(core, b) :
                             a == 2 ? core->busRead16(core, b) : core->busRead32(core, b);
            printf("%u\n", value);
        } else if (sscanf(line, "write16 %u %u", &a, &b) == 2) {
            core->busWrite16(core, a, (uint16_t)b);
            puts("ok");
        } else if (sscanf(line, "write %u %u", &a, &b) == 2) {
            core->busWrite8(core, a, (uint8_t)b);
            puts("ok");
        } else if (!strncmp(line, "shot ", 5)) {
            FILE* f = fopen(line + 5, "wb");
            if (!f)
                return 1;
            fprintf(f, "P6\n%u %u\n255\n", width, height);
            for (unsigned y = 0; y < height; y++)
                for (unsigned x = 0; x < width; x++) {
                    uint32_t c = video[y * 256 + x]; /* 0x00BBGGRR */
                    fputc(c & 0xFF, f);
                    fputc(c >> 8 & 0xFF, f);
                    fputc(c >> 16 & 0xFF, f);
                }
            fclose(f);
            puts("ok");
        } else if (!strcmp(line, "save")) {
            if (!state)
                state = malloc(core->stateSize(core));
            puts(state && core->saveState(core, state) ? "ok" : "fail");
        } else if (!strcmp(line, "load")) {
            puts(state && core->loadState(core, state) ? "ok" : "fail");
        } else {
            puts("unknown");
        }
        fflush(stdout);
    }
    core->deinit(core);
    return 0;
}
