/* C++ 侧被试 B：使用 C++17 的 std::filesystem 与 std::string_view。
   这是现实中最常见的「以为只是升级了标准，结果抬高了 ABI 地板」的入口：
   动态链接时 std::filesystem 会引入 GLIBCXX_3.4.26 及以上的符号需求。 */
#include <cstdio>
#include <filesystem>
#include <string>
#include <string_view>

int main() {
    namespace fs = std::filesystem;
    fs::path p = fs::path("/etc") / "os-release";
    std::string_view sv{"domestic-desktop-os"};
    bool exists = fs::exists(p);
    std::printf("PROBE_CXX_FS ok path=%s exists=%d sv=%zu\n",
                p.c_str(), exists ? 1 : 0, sv.size());
    return 0;
}
