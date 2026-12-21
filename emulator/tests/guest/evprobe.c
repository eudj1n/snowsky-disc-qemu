/* Opens an input device file for reading, appends one event of its own, then counts what
   reads give until EOF: what a reader started now would take from the device. */
#include <fcntl.h>
#include <stdio.h>
#include <unistd.h>

int main(int argc, char **argv){
  const char *path = argc > 1 ? argv[1] : "/dev/input/event0";
  unsigned char event[16] = {0}, buf[4096];
  long total = 0;
  ssize_t n;
  int reader = open(path, O_RDONLY), writer = open(path, O_WRONLY | O_APPEND);
  if (reader < 0 || writer < 0) { perror("open"); return 2; }
  if (write(writer, event, sizeof event) != sizeof event) { perror("write"); return 2; }
  while ((n = read(reader, buf, sizeof buf)) > 0) total += n;
  printf("read: %ld\n", total);
  return 0;
}
