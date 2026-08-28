/* C 侧被试：只用 C89 级别的库函数，外加 -lm 与 dlopen，代表最保守的 C 交付物。 */
#include <stdio.h>
#include <math.h>
#include <string.h>
#include <dlfcn.h>

int main(void) {
    char buf[64];
    snprintf(buf, sizeof buf, "%.4f", sqrt(2.0));
    void *h = dlopen(NULL, RTLD_NOW);
    printf("PROBE_C ok sqrt2=%s dlopen=%s strlen=%zu\n",
           buf, h ? "yes" : "no", strlen(buf));
    return 0;
}
