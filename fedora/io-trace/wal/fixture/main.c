// Disposable, single-threaded test workload. All files live in a private
// directory created here, except the ready/go markers in the scratch directory.
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <sqlite3.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

static int sql(sqlite3 *db, const char *text) {
    return sqlite3_exec(db, text, NULL, NULL, NULL);
}

static int nap(long ns) {
    struct timespec left = {.tv_sec = 0, .tv_nsec = ns};
    while (nanosleep(&left, &left) != 0) {
        if (errno != EINTR)
            return 1;
    }
    return 0;
}

static int workload(const char *path) {
    sqlite3 *writer = NULL, *reader = NULL;
    int rc = 1;
    if (sqlite3_open_v2(path, &writer, SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE, NULL)
        || sql(writer, "PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;"
               "PRAGMA wal_autocheckpoint=0; CREATE TABLE sample(x);"
               "INSERT INTO sample VALUES(zeroblob(2048));")
        || sqlite3_open_v2(path, &reader, SQLITE_OPEN_READONLY, NULL))
        goto done;
    if (sql(reader, "BEGIN; SELECT x FROM sample;")
        || sql(writer, "INSERT INTO sample VALUES(zeroblob(2048));")
        || nap(400000000)
        || sql(writer, "PRAGMA wal_autocheckpoint=1;"
               "INSERT INTO sample VALUES(zeroblob(2048));")
        || sql(reader, "COMMIT;")
        || sqlite3_wal_checkpoint_v2(writer, "main", SQLITE_CHECKPOINT_PASSIVE, NULL, NULL))
        goto done;
    rc = 0;
done:
    sqlite3_close(reader);
    sqlite3_close(writer);
    return rc;
}

int main(int argc, char **argv) {
    if (argc != 2 || chdir(argv[1]) != 0)
        return 2;
    umask(077);
    alarm(25);
    char private_dir[] = "wal-fixture.XXXXXX";
    if (!mkdtemp(private_dir))
        return 2;
    char path[128], sidecar[140];
    if (snprintf(path, sizeof(path), "%s/sample.db", private_dir) >= (int)sizeof(path))
        return 2;
    int ready = open("ready", O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
    if (ready < 0)
        return 2;
    close(ready);
    int rc = 2;
    for (int i = 0; i < 200; i++) {
        struct stat marker;
        if (lstat("go", &marker) == 0) {
            if (S_ISREG(marker.st_mode))
                rc = workload(path);
            break;
        }
        if (errno != ENOENT || nap(100000000))
            break;
    }
    unlink(path);
    snprintf(sidecar, sizeof(sidecar), "%s-wal", path);
    unlink(sidecar);
    snprintf(sidecar, sizeof(sidecar), "%s-shm", path);
    unlink(sidecar);
    rmdir(private_dir);
    return rc;
}
