/* The library types and constants the header-free SDK modules use (gdfs.c, adxf.c), for a game whose own headers do
 * not declare them: a workspace named by the library matcher has registry rows that keep these names (libwrite
 * known types). tools/gen_port.py writes into game.h, after rd_rt.h, each typedef below that a registry prototype
 * uses and the game's readable headers do not declare, and then the guarded constants (sdk_auto.type_lines). A game
 * that declares the types itself gets nothing from here. Values as the Shinobi gdFs and CRI ADXF headers give them
 * (gdFs 1.07 and 1.08, the builds of the games that boot). */
typedef struct GdfsHandle *GDFS;
typedef struct GdfsDirRec *GDFS_DIRREC;
typedef struct AdxFs *ADXF;
typedef void (*SdkProc)(void);
typedef s32 KMSTATUS;
typedef u32 KMPACKEDARGB;
typedef void (*KmCallbackFunc)(void *);
typedef struct K1Surface KMSURFACEDESC;
typedef struct K1VertexBuffDesc KMVERTEXBUFFDESC;
typedef struct K1VertexContext KMVERTEXCONTEXT;
typedef struct K1SysConfig K1SysConfig;
#ifndef GDD_SEEK_SET
#define GDD_SEEK_SET 0
#endif
#ifndef GDD_SEEK_CUR
#define GDD_SEEK_CUR 1
#endif
#ifndef GDD_SEEK_END
#define GDD_SEEK_END 2
#endif
#ifndef GDD_DRVSTAT_PAUSE
#define GDD_DRVSTAT_PAUSE 1
#endif
#ifndef GDD_DRVSTAT_STANDBY
#define GDD_DRVSTAT_STANDBY 2
#endif
#ifndef GDD_DRVSTAT_PLAY
#define GDD_DRVSTAT_PLAY 3
#endif
