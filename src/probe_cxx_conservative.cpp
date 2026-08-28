/* C++ 侧被试 A：只用 C++11 级别设施，代表保守的 C++ 交付物。 */
#include <cstdio>
#include <string>
#include <vector>
#include <algorithm>

int main() {
    std::vector<std::string> v{"kylin", "uos", "deepin", "openkylin"};
    std::sort(v.begin(), v.end());
    std::string joined;
    for (const auto &s : v) { joined += s; joined += ','; }
    std::printf("PROBE_CXX_CONS ok n=%zu head=%s len=%zu\n",
                v.size(), v.front().c_str(), joined.size());
    return 0;
}
