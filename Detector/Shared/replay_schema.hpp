#pragma once

#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <iosfwd>

namespace replay {

constexpr std::uint64_t internal_scale = 100'000'000;

struct ScaleConversion {
    std::uint64_t multiply = 1, divide = 1;
    bool convert(std::uint64_t& value) const;
};

struct ReplayScales {
    ScaleConversion price, quantity;
};

// Validate the schema and checksum before returning the file to its first record.
ReplayScales verify_schema(const std::filesystem::path& path, std::ifstream& binary,
                           std::size_t record_bytes);

}  // namespace replay
