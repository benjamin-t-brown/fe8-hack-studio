/* Giant standing map sprites (up to 64x64), drawn over a unit's footprint. */
#include "mechanics.h"

const struct MechGiant *Mech_GiantSprite(const struct MechConfig *cfg, int sprite)
{
    int i;

    for (i = 0; i < cfg->giantCount; i++)
        if (cfg->giants[i].sprite == sprite)
            return &cfg->giants[i];
    return 0;
}

/* The standing animation over its 72-tick cycle, as FE8 plays it: 0, 1, 2, 1. */
int Mech_GiantFrame(int phase)
{
    if (phase < 32)
        return 0;
    if (phase < 36)
        return 1;
    return phase < 68 ? 2 : 1;
}

/* Top-left of the 64x64 frame relative to the footprint's anchor tile, in
 * pixels: centred over the footprint and standing on its bottom edge. */
void Mech_GiantOrigin(int footWidth, int footHeight, int *dx, int *dy)
{
    *dx = footWidth * 8 - 32;
    *dy = footHeight * 16 - 64;
}

/* Size in tiles of a GBA object with the given shape and size bits. */
void Mech_ObjTiles(int shape, int size, int *width, int *height)
{
    static const uint8_t SIZES[3][4][2] = {
        { { 1, 1 }, { 2, 2 }, { 4, 4 }, { 8, 8 } }, /* square */
        { { 2, 1 }, { 4, 1 }, { 4, 2 }, { 8, 4 } }, /* wide */
        { { 1, 2 }, { 1, 4 }, { 2, 4 }, { 4, 8 } }, /* tall */
    };

    shape = shape > 2 ? 0 : shape;
    *width = SIZES[shape][size & 3][0];
    *height = SIZES[shape][size & 3][1];
}

/* Whether two tile rectangles of the 32-tile-wide (2D mapped) OBJ sheet meet. */
int Mech_TilesOverlap(int a, int aWidth, int aHeight, int b, int bWidth, int bHeight)
{
    const int ax = a & 31, ay = a >> 5, bx = b & 31, by = b >> 5;

    return ax < bx + bWidth && bx < ax + aWidth && ay < by + bHeight && by < ay + aHeight;
}

#ifdef MECH_GBA

/* gUnitSpriteSlots, the head of gSMSHandleArray and gBmSt.camera. */
#define gUnitSpriteSlots ((const u8 *)0x02033F40)
#define gSMSHandleHead ((struct SMSHandle *)0x0203A018)
#define gCameraX (*(volatile s16 *)0x0202BCBC)
#define gCameraY (*(volatile s16 *)0x0202BCBE)
#define gObject16x16 ((const u16 *)0x08590F4C)
#define gObject32x32 ((const u16 *)0x08590F54)
#define gObject16x32 ((const u16 *)0x08590F6C)

#define GetGameClock ROM_FN(int, 0x08000D28, void)
#define Modulo ROM_FN(int, 0x080D1B4C, int, int)
#define PutSpriteIcons ROM_FN(void, 0x080275E8, void)
#define PushOam ROM_FN(void, 0x08002BB8, int, int, const u16 *, int)

#define HW_OAM ((const volatile u16 *)0x07000000)
#define OBJ_VRAM ((volatile u32 *)0x06010000)
/* The last 2 KiB of gGenericBuffer: only live while this hook runs. */
#define SCRATCH ((u32 *)(0x02020188 + 0x1800))

struct SMSHandle {
    struct SMSHandle *next;
    s16 x, y;
    u16 oam2;
    u8 pad, config;
};

/* Upper OBJ tiles as 4x4 blocks: rows 16-19, 24-27 and 12-15. The game only
 * borrows them for effects and portraits, which is detected (see Claim). */
#define BLOCKS 24
static int BlockTile(int block)
{
    static const u16 ROWS[3] = { 0x200, 0x300, 0x180 };

    return ROWS[block >> 3] + (block & 7) * 4;
}

struct GiantBlock {
    u8 owner; /* giant index + 1 */
    u8 piece, frame, cooldown;
    u32 sum, seen;
};

/* Near the end of EWRAM, below the fe8_features state at 0x0203FF80. */
#define STATE ((struct GiantState *)0x0203FE00)
#define STATE_MAGIC 0x544E4147u /* "GANT" */

struct GiantState {
    u32 magic, tick;
    struct GiantBlock blocks[BLOCKS];
};

static u32 BlockSum(int tile)
{
    const volatile u32 *row = OBJ_VRAM + tile * 8;
    u32 sum = 0;
    int y, x;

    for (y = 0; y < 4; y++, row += 32 * 8)
        for (x = 0; x < 32; x++)
            sum = ((sum << 5) | (sum >> 27)) ^ row[x];
    return sum;
}

/* Whether any object on screen (last frame's OAM) draws from the block. */
static int BlockOnScreen(int tile)
{
    int i;

    for (i = 0; i < 128; i++) {
        const u16 attr0 = HW_OAM[i * 4], attr1 = HW_OAM[i * 4 + 1], attr2 = HW_OAM[i * 4 + 2];
        const int y = attr0 & 0xFF;
        int width, height;

        if ((attr0 & 0x300) == 0x200 || (y >= 160 && y < 192))
            continue;
        Mech_ObjTiles(attr0 >> 14, attr1 >> 14, &width, &height);
        if (Mech_TilesOverlap(attr2 & 0x3FF, width, height, tile, 4, 4))
            return 1;
    }
    return 0;
}

static void Upload(int tile, const void *source, int piece, const void **loaded)
{
    volatile u32 *out = OBJ_VRAM + tile * 8;
    const u32 *in = SCRATCH + piece * 128;
    int y, x;

    if (*loaded != source) {
        register const void *r0 __asm__("r0") = source;
        register void *r1 __asm__("r1") = SCRATCH;

        __asm__ volatile("swi 0x11" : "+l"(r0), "+l"(r1) : : "r2", "r3", "memory");
        *loaded = source;
    }
    for (y = 0; y < 4; y++, out += 32 * 8)
        for (x = 0; x < 32; x++)
            out[x] = *in++;
}

/* The VRAM tile holding `piece` of a giant's current frame, or -1 if the OBJ
 * tiles are all taken. A block someone else wrote to is given up for a while. */
static int Claim(struct GiantState *state, const struct MechGiant *giant, int owner, int piece,
                 int frame, const void **loaded)
{
    const void *source = (const void *)giant->frames[frame];
    struct GiantBlock *block;
    int i;

    for (i = 0; i < BLOCKS; i++) {
        block = &state->blocks[i];
        if (block->owner != owner || block->piece != piece)
            continue;
        if (block->seen != state->tick && BlockSum(BlockTile(i)) != block->sum) {
            block->owner = 0;
            block->cooldown = 60;
            break;
        }
        block->seen = state->tick;
        if (block->frame != frame) {
            Upload(BlockTile(i), source, piece, loaded);
            block->frame = (u8)frame;
            block->sum = BlockSum(BlockTile(i));
        }
        return BlockTile(i);
    }
    for (i = 0; i < BLOCKS; i++) {
        block = &state->blocks[i];
        if (block->cooldown || (block->owner && state->tick - block->seen < 2)
            || BlockOnScreen(BlockTile(i)))
            continue;
        Upload(BlockTile(i), source, piece, loaded);
        block->owner = (u8)owner;
        block->piece = (u8)piece;
        block->frame = (u8)frame;
        block->seen = state->tick;
        block->sum = BlockSum(BlockTile(i));
        return BlockTile(i);
    }
    return -1;
}

static void Footprint(const struct SMSHandle *handle, int *width, int *height)
{
    int id;

    *width = *height = 1;
    for (id = 1; id < 0xC0; id++) {
        const struct Unit *unit = GetUnit(id);

        if (unit && unit->pCharacterData && unit->pClassData
            && *(const struct SMSHandle *const *)((const u8 *)unit + 0x3C) == handle) {
            Mech_Footprint(MECH_CONFIG, unit->pCharacterData[4], unit->pClassData[4], width, height);
            return;
        }
    }
}

/* Draws the 64x64 frame; 0 if there was no room for its tiles. */
static int PutGiant(struct GiantState *state, const struct MechGiant *giant, int index, int left,
                    int top, int attr2, const void **loaded)
{
    const int frame = Mech_GiantFrame(Modulo(GetGameClock(), 72));
    int tiles[MECH_GIANT_PIECES];
    int piece;

    if (left <= -64 || left >= 240 || top <= -64 || top >= 160)
        return 1;
    for (piece = 0; piece < MECH_GIANT_PIECES; piece++) {
        tiles[piece] = Claim(state, giant, index + 1, piece, frame, loaded);
        if (tiles[piece] < 0)
            return 0;
    }
    for (piece = 0; piece < MECH_GIANT_PIECES; piece++) {
        const int x = left + (piece & 1) * 32, y = top + (piece >> 1) * 32;

        if (x > -32 && x < 240 && y > -32 && y < 160)
            PushOam((x + 0x200) & 0x1FF, (y + 0x100) & 0xFF, gObject32x32, attr2 + tiles[piece]);
    }
    return 1;
}

/* FE8's own drawing of one standing sprite. */
static void PutStanding(const struct SMSHandle *handle, int x, int y, int shake)
{
    const int config = handle->config & 0xF;
    const int size = config < 3 ? config : config - 3;
    const int attr2 = handle->oam2 + (config < 3 ? 0x800 : 0xC00);

    if (config > 5 || x < -16 || x > 240 || y < -32 || y > 160)
        return;
    if (size == 2)
        x -= 8;
    if (size)
        y -= 16;
    PushOam((x + shake + 0x200) & 0x1FF, (y + 0x100) & 0xFF,
            size == 0 ? gObject16x16 : size == 1 ? gObject16x32 : gObject32x32, attr2);
}

/* Replaces PutUnitSpritesOam (0x080273A4), keeping its draw order. */
void Hook_PutUnitSpritesOam(void)
{
    const struct MechConfig *cfg = MECH_CONFIG;
    struct GiantState *state = STATE;
    const struct SMSHandle *handle = gSMSHandleHead->next;
    const void *loaded = 0;
    int i;

    if (state->magic != STATE_MAGIC) {
        u32 *word = (u32 *)state;

        for (i = 0; i < (int)(sizeof(*state) / 4); i++)
            word[i] = 0;
        state->magic = STATE_MAGIC;
    }
    state->tick++;
    for (i = 0; i < BLOCKS; i++)
        if (state->blocks[i].cooldown)
            state->blocks[i].cooldown--;

    PutSpriteIcons();
    for (; handle; handle = handle->next) {
        int x = handle->x - gCameraX, y = handle->y - gCameraY;
        const int shake = (handle->config & 0x40) ? GetGameClock() & 2 : 0;
        const int tile = handle->oam2 & 0x3FF;

        if (handle->config & 0x80)
            continue;
        for (i = 0; i < cfg->giantCount; i++) {
            const int slot = gUnitSpriteSlots[cfg->giants[i].sprite];

            if (slot != 0xFF && tile == 0x80 + slot * 2)
                break;
        }
        if (i < cfg->giantCount) {
            const int layer = (handle->config & 0xF) < 3 ? 0x800 : 0xC00;
            int width, height, dx, dy;

            Footprint(handle, &width, &height);
            Mech_GiantOrigin(width, height, &dx, &dy);
            if (PutGiant(state, &cfg->giants[i], i, x + dx + shake, y + dy,
                         (handle->oam2 & 0xF000) + layer, &loaded))
                continue;
            x += (width - 1) * 8; /* the small stand-in sprite, centred */
            y += (height - 1) * 16;
        }
        PutStanding(handle, x, y, shake);
    }
}

#endif /* MECH_GBA */
