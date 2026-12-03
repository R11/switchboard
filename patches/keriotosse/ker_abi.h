/* ker_abi.h: the game's SHC code keeps MACH/MACL across calls and GCC does not, so every entry the game calls saves
 * both first and restores them before it returns (D25). */
#ifndef KER_ABI_H
#define KER_ABI_H

#if defined(__sh__)
#define KER_MAC_SAVE \
    u32 ker_mach_, ker_macl_; \
    __asm__ volatile ("sts mach,%0\n\tsts macl,%1" : "=r"(ker_mach_), "=r"(ker_macl_) :: "memory")
#define KER_MAC_RESTORE \
    __asm__ volatile ("lds %0,mach\n\tlds %1,macl" :: "r"(ker_mach_), "r"(ker_macl_) : "memory")
#else
#define KER_MAC_SAVE    do { } while (0)
#define KER_MAC_RESTORE do { } while (0)
#endif

#endif
