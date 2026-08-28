/* 形态二：pybind11 C++ 扩展。刻意用 C++17 与 std::string_view，
   这样它的 GLIBCXX 需求会随构建基座的 gcc 一起浮动，是很好的观测点。 */
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>
#include <string>
#include <string_view>
#include <vector>
#include <algorithm>

std::vector<std::string> sorted_unique(std::vector<std::string> v) {
    std::sort(v.begin(), v.end());
    v.erase(std::unique(v.begin(), v.end()), v.end());
    return v;
}
std::size_t sv_len(const std::string &s) { std::string_view sv{s}; return sv.size(); }

PYBIND11_MODULE(pybext, m) {
    m.def("sorted_unique", &sorted_unique);
    m.def("sv_len", &sv_len);
}
