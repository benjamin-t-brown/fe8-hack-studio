/* Inventory-gated retaliation: a defender only counter-attacks while it carries
 * a COUNTER_ELIGIBLE weapon (by weapon type or item id). */
#include "mechanics.h"

int Mech_ItemIsCounterEligible(const struct MechConfig *cfg, uint16_t item,
                               const struct MechItemDb *db)
{
    const int id = item & 0xFF;
    int type;

    if (!item || !(db->attributes(db->ctx, item) & MECH_IA_WEAPON))
        return 0;
    if (cfg->counterItems[id >> 3] & (1u << (id & 7)))
        return 1;
    type = db->type(db->ctx, item);
    return type >= 0 && type < 32 && (cfg->counterTypeMask >> type & 1u);
}

int Mech_CanCounter(const struct MechConfig *cfg, const uint16_t *items, int count,
                    const struct MechItemDb *db)
{
    int i;

    /* Unrestricted is vanilla: it also covers weapons outside the inventory (ballistae). */
    if (cfg->counterTypeMask == MECH_COUNTER_ANY)
        return 1;
    for (i = 0; i < count; i++)
        if (Mech_ItemIsCounterEligible(cfg, items[i], db))
            return 1;
    return 0;
}

#ifdef MECH_GBA

/* Overwritten by build_rom.py; the linker script puts it at the start of the blob. */
__attribute__((section(".mech_config"), used))
const volatile struct MechConfig gMechConfig = { .magic = MECH_CONFIG_MAGIC,
                                                 .counterTypeMask = MECH_COUNTER_ANY };
/* build_rom.py checks its packing against this. */
__attribute__((used)) const u32 gMechConfigSize = sizeof(struct MechConfig);

static int DbType(void *ctx, uint16_t item)
{
    (void)ctx;
    return GetItemType(item);
}

static uint32_t DbAttributes(void *ctx, uint16_t item)
{
    (void)ctx;
    return GetItemAttributes(item);
}

/* The vanilla BattleInitTargetCanCounter: its overwritten prologue, then the rest. */
__attribute__((naked)) static void VanillaCanCounter(void)
{
    __asm__(
        "push {r4, lr}\n"
        "ldr r1, =0x0203A56C\n"
        "ldr r0, [r1, #4]\n"
        "ldrb r0, [r0, #4]\n"
        "ldr r3, =0x0802C84D\n"
        "bx r3\n"
        ".ltorg\n");
}

/* Replaces BattleInitTargetCanCounter (0x0802C844). */
void Hook_BattleInitTargetCanCounter(void)
{
    static const struct MechItemDb db = { DbType, DbAttributes, 0 };

    VanillaCanCounter();
    if (!Mech_CanCounter(MECH_CONFIG, gBattleTarget->unit.items, 5, &db)) {
        gBattleTarget->weapon = 0;
        gBattleTarget->canCounter = 0;
    }
}

#endif /* MECH_GBA */
