/* Calls into the preloaded fbshim as stock programs do, outside a guest, so a
   firmware-free test can read the answers. Dynamically linked: the shim interposes
   libc's read and ioctl. Paths are the test's root plus the guest path.

     shimprobe read ROOT PATH nonblock|block     PATH read to its end
     shimprobe power ROOT                        V2.73's app supervisor power path
     shimprobe charge ROOT                       V2.73's charge_anim: charger byte, power key
     shimprobe reboot ROOT HEX                   libc reboot(HEX) in a child, only when fbshim
                                                 answers it: did it return within 0.5 s? */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <signal.h>
#include <sys/reboot.h>
#include <sys/wait.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

static char root[4096];

static const char *at(const char *path)
{
    static char full[2][4096];
    static int which;
    which = !which;
    snprintf(full[which], sizeof full[which], "%s%s", root, path);
    return full[which];
}

static double now_ms(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1e3 + t.tv_nsec / 1e6;
}

/* Reads from the start until the end, one line per read, as an idle reader meets it. */
static int read_to_end(const char *path, int nonblock)
{
    char buffer[256];
    long n;
    int fd = open(at(path), O_RDONLY | (nonblock ? O_NONBLOCK : 0) | O_CLOEXEC);
    if (fd < 0)
        return 2;
    do {
        errno = 0;
        double start = now_ms();
        n = read(fd, buffer, sizeof buffer);
        double took = now_ms() - start;
        printf("read %ld errno %d ms %.3f\n", n, n < 0 ? errno : 0, took);
    } while (n > 0);
    return 0;
}

static void report(const char *name, long result)
{
    printf("%s %ld\n", name, result);
}

/* A failed passthrough ioctl comes back as -errno from the shim: report any failure as -1. */
static long request(int fd, unsigned long code)
{
    long result = ioctl(fd, code, 0);
    return result < 0 ? -1 : result;
}

/* mq_player --app with power_manage y (V2.73 0x524390, 0x524100, 0x5245d0). */
static int power(void)
{
    unsigned char role = 0xff;
    int sample = -1;
    int sgm = open(at("/dev/sgm41513"), O_RDWR | O_CLOEXEC);
    int aw = open(at("/dev/aw35615"), O_RDWR | O_CLOEXEC);
    int adc = open(at("/dev/jz_adc_aux_1"), O_RDWR);
    if (sgm < 0 || aw < 0 || adc < 0)
        return 2;
    report("adc-enable", request(adc, 0x2000410b));
    report("sink", request(aw, 0x20004e26));
    report("charge-off", request(sgm, 0x20004928));
    report("cloexec", fcntl(adc, F_SETFD, FD_CLOEXEC));
    report("role-bytes", read(aw, &role, 1));
    report("role", role);
    report("adc-bytes", read(adc, &sample, 4));
    report("adc", sample);
    report("charge-on", request(sgm, 0x20004929));
    report("otg-on", request(sgm, 0x2000492c));
    report("adc-disable", request(adc, 0x20004116));
    return 0;
}

/* V2.73's charge_anim (0x401e94, 0x40143c): the USB-C controller's byte, then pin pe31. */
static int charge(void)
{
    unsigned char role = 0;
    char pin[8] = "pe31";
    int aw = open(at("/dev/aw35615"), O_RDWR);
    int gpio = open(at("/dev/gpio"), O_RDWR);
    if (aw < 0 || gpio < 0)
        return 2;
    report("role-bytes", read(aw, &role, 1));
    report("role", role);
    long level = ioctl(gpio, 0x2000477a, pin);
    report("pe31", level < 0 ? -1 : level);
    return 0;
}

/* The shim must own reboot: a passthrough would reach the host kernel. */
static int request_reboot(const char *hex)
{
    Dl_info info;
    if (!dladdr((void *)reboot, &info) || !info.dli_fname || !strstr(info.dli_fname, "fbshim"))
        return 3;
    pid_t child = fork();
    if (child < 0)
        return 2;
    if (!child)
        _exit(reboot((int)strtoul(hex, 0, 16)) ? 1 : 0);
    usleep(500000);
    int status;
    report("returned", waitpid(child, &status, WNOHANG) == child);
    kill(child, SIGKILL);
    waitpid(child, &status, 0);
    return 0;
}

int main(int argc, char **argv)
{
    if (argc < 3)
        return 2;
    snprintf(root, sizeof root, "%s", argv[2]);
    if (!strcmp(argv[1], "read") && argc == 5)
        return read_to_end(argv[3], !strcmp(argv[4], "nonblock"));
    if (!strcmp(argv[1], "power"))
        return power();
    if (!strcmp(argv[1], "charge"))
        return charge();
    if (!strcmp(argv[1], "reboot") && argc == 4)
        return request_reboot(argv[3]);
    return 2;
}
