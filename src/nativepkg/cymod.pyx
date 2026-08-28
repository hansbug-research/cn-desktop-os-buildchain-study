# 形态三：Cython 模块，编译成 C 后再编成扩展。
def poly_eval(double x, int n):
    cdef double acc = 0.0
    cdef int i
    for i in range(n):
        acc = acc * x + (i % 7) + 1
    return acc
