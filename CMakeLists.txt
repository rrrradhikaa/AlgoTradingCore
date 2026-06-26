cmake_minimum_required(VERSION 3.15)
project(AlgoTradingCore CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

if (MSVC)
    add_compile_options(/W4)
else()
    add_compile_options(-Wall -Wextra)
endif()

add_library(core_lib STATIC
    core/src/orderbook.cpp
    core/src/matching_engine.cpp
)
target_include_directories(core_lib PUBLIC core/include)

add_executable(orderbook_main core/src/main.cpp)
target_link_libraries(orderbook_main PRIVATE core_lib)

# --------------------------------------------------------------------------
# Unit tests via GoogleTest
# --------------------------------------------------------------------------
include(FetchContent)

FetchContent_Declare(
    googletest
    URL https://github.com/google/googletest/archive/refs/heads/main.zip
)

FetchContent_MakeAvailable(googletest)

enable_testing()

add_executable(algo_tests
    core/tests/test_orderbook.cpp
    core/tests/test_matching.cpp
)

target_include_directories(algo_tests PRIVATE core/include)

target_link_libraries(algo_tests PRIVATE
    core_lib
    GTest::gtest_main
)

include(GoogleTest)
gtest_discover_tests(algo_tests)