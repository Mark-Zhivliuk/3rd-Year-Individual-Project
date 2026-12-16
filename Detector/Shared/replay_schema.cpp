#include "replay_schema.hpp"

#include <algorithm>
#include <array>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <limits>
#include <stdexcept>
#include <string>

// picojson v1.3.0 and PicoSHA2 v1.0.1. Licences are in the vendored headers.
#define PICOJSON_USE_INT64
#include "third_party/picojson.h"
#include "third_party/picosha2.h"

namespace replay {

bool ScaleConversion::convert(std::uint64_t& value) const {
    if (multiply > 1) {
        if (value > std::numeric_limits<std::uint64_t>::max() / multiply) return false;
        value *= multiply;
    } else if (divide > 1) {
        if (value % divide != 0) return false;
        value /= divide;
    }
    return true;
}

namespace {

std::uint64_t integer_field(const picojson::value& schema, const char* key) {
    const auto& value = schema.get(key);
    if (!value.is<std::int64_t>() || value.get<std::int64_t>() < 0)
        throw std::runtime_error(std::string("missing or invalid ") + key);
    return static_cast<std::uint64_t>(value.get<std::int64_t>());
}

ScaleConversion scale_conversion(const picojson::value& schema, const char* key) {
    const auto scale = integer_field(schema, key);
    // prepare_replay.py accepts 0 to 12 fractional decimal places.
    for (std::uint64_t power = 1; power <= 1'000'000'000'000; power *= 10) {
        if (scale == power)
            return {std::max<std::uint64_t>(1, internal_scale / scale),
                    std::max<std::uint64_t>(1, scale / internal_scale)};
    }
    throw std::runtime_error(std::string("unsupported ") + key);
}

}  // namespace

ReplayScales verify_schema(const std::filesystem::path& path, std::ifstream& binary,
                           std::size_t record_bytes) {
    const auto schema_path = path.parent_path() / "binary_schema.json";
    std::ifstream metadata(schema_path);
    if (!metadata) throw std::runtime_error("cannot open " + schema_path.string());
    const std::string json{std::istreambuf_iterator<char>(metadata), {}};
    picojson::value schema;
    std::string error;
    const auto end = picojson::parse(schema, json.begin(), json.end(), &error);
    if (!error.empty() || !schema.is<picojson::object>() ||
        json.find_first_not_of(" \t\r\n", end - json.begin()) != std::string::npos)
        throw std::runtime_error("invalid binary_schema.json");

    if (integer_field(schema, "schema_version") != 1 ||
        integer_field(schema, "header_bytes") != 0 ||
        integer_field(schema, "record_bytes") != record_bytes ||
        schema.get("struct_format") != picojson::value("<QQQQQIIIIQQQQ") ||
        schema.get("byte_order") != picojson::value("little"))
        throw std::runtime_error("incompatible binary record layout");

    const auto& pairs = schema.get("pair_ids");
    if (!pairs.is<picojson::object>() || pairs.get<picojson::object>().size() != 3 ||
        pairs.get("0") != picojson::value("BTC/USD") ||
        pairs.get("1") != picojson::value("ETH/BTC") ||
        pairs.get("2") != picojson::value("ETH/USD"))
        throw std::runtime_error("incompatible pair_ids");

    const ReplayScales scales{scale_conversion(schema, "price_scale"),
                              scale_conversion(schema, "quantity_scale")};
    const auto records = integer_field(schema, "records");
    const auto& digest = schema.get("binary_sha256");
    if (!digest.is<std::string>()) throw std::runtime_error("missing or invalid binary_sha256");

    // v1 has no header. Bind the scales to this binary before emitting any decisions.
    std::array<unsigned char, 65536> buffer;
    std::uint64_t bytes = 0;
    picosha2::hash256_one_by_one hash;
    while (binary.read(reinterpret_cast<char*>(buffer.data()), buffer.size()) || binary.gcount()) {
        const auto n = binary.gcount();
        hash.process(buffer.begin(), buffer.begin() + n);
        bytes += static_cast<std::uint64_t>(n);
    }
    if (!binary.eof() || binary.bad()) throw std::runtime_error("error reading quote binary");
    if (bytes % record_bytes != 0 || bytes / record_bytes != records)
        throw std::runtime_error("binary length differs from schema record count");
    hash.finish();
    if (picosha2::get_hash_hex_string(hash) != digest.get<std::string>())
        throw std::runtime_error("binary_sha256 mismatch");
    binary.clear();
    if (!binary.seekg(0)) throw std::runtime_error("cannot rewind quote binary");
    return scales;
}

}  // namespace replay
