/* A weapon type without ranks: anyone may wield it and it never gains WExp.
 * The items of the type and its 16x16 icon are data, patched by build_rom.py. */
#include "mechanics.h"

int Mech_IsRankless(const struct MechConfig *cfg, int itemType)
{
    return cfg->ranklessType != 0 && itemType == cfg->ranklessType;
}

/* Only the non-rank restrictions remain. build_rom.py rejects locked items. */
int Mech_CanUseRankless(uint32_t attributes, int silenced)
{
    if (!(attributes & MECH_IA_WEAPON))
        return 0;
    return !(silenced && (attributes & MECH_IA_MAGIC));
}

/* FE8 treats a negative weapon exp as "nothing gained". */
int Mech_WeaponExp(const struct MechConfig *cfg, int itemType, int vanillaWexp)
{
    return Mech_IsRankless(cfg, itemType) ? -1 : vanillaWexp;
}

const char *Mech_WeaponTypeName(const struct MechConfig *cfg, int itemType)
{
    return Mech_IsRankless(cfg, itemType) ? cfg->ranklessName : 0;
}

#ifdef MECH_GBA

struct BanimDef { u16 wtype, index; };

__attribute__((naked)) static int VanillaCanUseWeapon(struct Unit *unit, int item)
{
    (void)unit;
    (void)item;
    __asm__(
        "push {r4, r5, lr}\n"
        "mov r4, r0\n"
        "mov r5, r1\n"
        "cmp r5, #0\n"
        "ldr r3, =0x0801657D\n" /* ldr and bx keep the flags */
        "bx r3\n"
        ".ltorg\n");
}

__attribute__((naked)) static int VanillaWeaponExp(struct BattleUnit *bu)
{
    (void)bu;
    __asm__(
        "push {r4, r5, r6, r7, lr}\n"
        "mov r7, r0\n"
        "mov r0, #11\n"
        "ldrsb r0, [r7, r0]\n"
        "ldr r3, =0x0802C0BD\n"
        "bx r3\n"
        ".ltorg\n");
}

__attribute__((naked)) static const char *VanillaTypeName(int type)
{
    (void)type;
    __asm__(
        "push {r4, r5, lr}\n"
        "sub sp, #44\n"
        "mov r2, sp\n"
        "ldr r1, =0x08016E4C\n" /* the function's literal pool entry */
        "ldr r1, [r1]\n"
        "ldr r3, =0x08016E29\n"
        "bx r3\n"
        ".ltorg\n");
}

__attribute__((naked)) static int VanillaAnimationId(struct Unit *unit, const struct BanimDef *def,
                                                     int item, u32 *out)
{
    (void)unit;
    (void)def;
    (void)item;
    (void)out;
    __asm__(
        "push {r4, r5, r6, r7, lr}\n"
        "mov r7, r10\n"
        "mov r6, r9\n"
        "mov r5, r8\n"
        "push {r5, r6, r7}\n"
        "sub sp, #12\n"
        "mov r4, r1\n"
        "mov r9, r3\n" /* the argument in r3 is saved: r3 is free now */
        "ldr r3, =0x08058859\n"
        "bx r3\n"
        ".ltorg\n");
}

/* Replaces CanUnitUseWeapon (0x08016574). */
int Hook_CanUnitUseWeapon(struct Unit *unit, int item)
{
    if (item && Mech_IsRankless(MECH_CONFIG, GetItemType(item)))
        return Mech_CanUseRankless(GetItemAttributes(item),
                                   (unit->statusByte & 0xF) == UNIT_STATUS_SILENCED);
    return VanillaCanUseWeapon(unit, item);
}

/* Replaces GetBattleUnitUpdatedWeaponExp (0x0802C0B4). */
int Hook_GetBattleUnitUpdatedWeaponExp(struct BattleUnit *bu)
{
    if (bu->weapon && Mech_IsRankless(MECH_CONFIG, GetItemType(bu->weapon)))
        return -1;
    return VanillaWeaponExp(bu);
}

/* Replaces GetWeaponTypeDisplayString (0x08016E20): vanilla has no entry for the type. */
const char *Hook_GetWeaponTypeDisplayString(int type)
{
    const char *name = Mech_WeaponTypeName(MECH_CONFIG, type);
    return name ? name : VanillaTypeName(type);
}

/* Replaces GetBattleAnimationId (0x08058848): no class lists the new type, so
 * fall back to the class's first animation. */
int Hook_GetBattleAnimationId(struct Unit *unit, const struct BanimDef *def, int item, u32 *out)
{
    int id = VanillaAnimationId(unit, def, item, out);

    if ((u16)id == 0xFFFF && def && item && Mech_IsRankless(MECH_CONFIG, GetItemType(item))) {
        *out = 0;
        id = (u16)(def[0].index - 1);
    }
    return id;
}

#endif /* MECH_GBA */
