import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

class VehicleStore {
  static const _historyKey = 'autocheck_vehicle_history_v1';
  static const _favoritesKey = 'autocheck_vehicle_favorites_v1';

  static String _vehicleId({required String vin, required String plate}) {
    final value = vin.trim().isNotEmpty ? vin.trim().toUpperCase() : plate.trim().toUpperCase();
    return value;
  }

  static Future<List<Map<String, dynamic>>> getHistory() async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString(_historyKey);
    if (raw == null) return [];
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! List) return [];
      return decoded.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
    } catch (_) {
      return [];
    }
  }

  static Future<void> saveCheck({
    required String vin,
    required String plate,
    required Map<String, dynamic> result,
  }) async {
    final id = _vehicleId(vin: vin, plate: plate);
    if (id.isEmpty) return;
    final history = await getHistory();
    history.removeWhere((item) => item['id'] == id);
    history.insert(0, {
      'id': id,
      'vin': vin,
      'plate': plate,
      'checked_at': DateTime.now().toIso8601String(),
      'result': result,
    });
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_historyKey, jsonEncode(history.take(100).toList()));
  }

  static Future<List<Map<String, dynamic>>> getFavorites() async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString(_favoritesKey);
    if (raw == null) return [];
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! List) return [];
      return decoded.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
    } catch (_) {
      return [];
    }
  }

  static Future<bool> isFavorite(String vin, String plate) async {
    final id = _vehicleId(vin: vin, plate: plate);
    final favorites = await getFavorites();
    return favorites.any((item) => item['id'] == id);
  }

  static Future<bool> toggleFavorite({
    required String vin,
    required String plate,
    required Map<String, dynamic> result,
  }) async {
    final id = _vehicleId(vin: vin, plate: plate);
    final favorites = await getFavorites();
    final existing = favorites.indexWhere((item) => item['id'] == id);
    final prefs = await SharedPreferences.getInstance();
    if (existing >= 0) {
      favorites.removeAt(existing);
      await prefs.setString(_favoritesKey, jsonEncode(favorites));
      return false;
    }
    favorites.insert(0, {
      'id': id,
      'vin': vin,
      'plate': plate,
      'saved_at': DateTime.now().toIso8601String(),
      'result': result,
    });
    await prefs.setString(_favoritesKey, jsonEncode(favorites.take(100).toList()));
    return true;
  }

  static Future<void> removeFavorite(String id) async {
    final favorites = await getFavorites();
    favorites.removeWhere((item) => item['id'] == id);
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_favoritesKey, jsonEncode(favorites));
  }

  static Future<void> clearHistory() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_historyKey);
  }
}
