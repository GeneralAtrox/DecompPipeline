/* Standalone entry point for the headless scanline player. */
int gba_gpu_replay(int argc, char **argv);
int main(int argc, char **argv) { return gba_gpu_replay(argc, argv); }
