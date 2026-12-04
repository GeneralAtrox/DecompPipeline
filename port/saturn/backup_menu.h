#pragma once
enum { BACKUP_COPY, BACKUP_REMOVE, BACKUP_CLEAR };
enum { BACKUP_OK, BACKUP_FAILED, BACKUP_EXISTS, BACKUP_FULL };
void sat_bup_save_dir(const char *dir);
void sat_bup_path(const char *path);
void backup_menu_open(void);
int backup_count(int device);
unsigned backup_free(int device);
unsigned backup_info(int device,int index,char name[12],char comment[12]);
int backup_change(int device,int op,int index,int overwrite);
