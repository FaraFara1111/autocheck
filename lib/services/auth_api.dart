import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;

import 'autocheck_api.dart';

class AuthApi {
  static const FlutterSecureStorage _storage = FlutterSecureStorage();
  static const String _tokenKey = 'autocheck_access_token';

  static Future<String?> readToken() => _storage.read(key: _tokenKey);

  static Future<void> saveToken(String token) =>
      _storage.write(key: _tokenKey, value: token);

  static Future<void> clearToken() => _storage.delete(key: _tokenKey);

  static Future<Map<String, dynamic>> register({
    required String email,
    required String password,
  }) async {
    final data = await _send(
      'POST',
      '/auth/register',
      body: {'email': email, 'password': password},
    );
    await _saveSession(data);
    return data;
  }

  static Future<Map<String, dynamic>> login({
    required String email,
    required String password,
  }) async {
    final data = await _send(
      'POST',
      '/auth/login',
      body: {'email': email, 'password': password},
    );
    await _saveSession(data);
    return data;
  }

  static Future<Map<String, dynamic>> fullReport({
    String? vin,
    String? plate,
  }) async {
    final token = await readToken();
    if (token == null || token.isEmpty) {
      throw const AuthException('Войдите в аккаунт');
    }
    final keyStorageName = _fullReportKeyStorageName(vin, plate);
    final idempotencyKey = await _pendingFullReportKey(keyStorageName);
    try {
      final result = await _send(
        'POST',
        '/check-car/full',
        token: token,
        body: {'vin': vin, 'plate': plate},
        extraHeaders: {'Idempotency-Key': idempotencyKey},
      );
      await _storage.delete(key: keyStorageName);
      return result;
    } on AuthException catch (error) {
      if (const {400, 402, 422, 502}.contains(error.statusCode)) {
        await _storage.delete(key: keyStorageName);
      }
      rethrow;
    }
  }

  static String _fullReportKeyStorageName(String? vin, String? plate) {
    final vehicle = '${vin?.trim().toUpperCase() ?? ''}|'
        '${plate?.replaceAll(' ', '').replaceAll('-', '').toUpperCase() ?? ''}';
    return 'autocheck_full_report_${base64Url.encode(utf8.encode(vehicle))}';
  }

  static Future<String> _pendingFullReportKey(String storageKey) async {
    final existing = await _storage.read(key: storageKey);
    if (existing != null && existing.isNotEmpty) return existing;

    final random = Random.secure();
    final bytes = List<int>.generate(16, (_) => random.nextInt(256));
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    final hex = bytes.map((byte) => byte.toRadixString(16).padLeft(2, '0')).join();
    final key = '${hex.substring(0, 8)}-${hex.substring(8, 12)}-'
        '${hex.substring(12, 16)}-${hex.substring(16, 20)}-${hex.substring(20)}';
    await _storage.write(key: storageKey, value: key);
    return key;
  }

  static Future<Map<String, dynamic>> me() async {
    final token = await readToken();
    if (token == null || token.isEmpty) {
      throw AuthException('Войдите в аккаунт');
    }

    try {
      return await _send(
        'GET',
        '/auth/me',
        token: token,
      );
    } on AuthException catch (error) {
      if (error.statusCode == 401) {
        await clearToken();
      }
      rethrow;
    }
  }


  static Future<Map<String, dynamic>> redeemPromo(String code) async {
    final token = await readToken();
    if (token == null || token.isEmpty) {
      throw const AuthException('Войдите в аккаунт');
    }
    return _send('POST', '/promo/redeem',
        token: token, body: {'code': code});
  }

  static Future<List<Map<String, dynamic>>> walletHistory() async {
    final token = await readToken();
    if (token == null || token.isEmpty) {
      throw const AuthException('Войдите в аккаунт');
    }
    final data = await _send('GET', '/wallet/history', token: token);
    final items = data['items'];
    if (items is! List) return [];
    return items.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> adminOverview() async {
    final token = await readToken();
    if (token == null || token.isEmpty) throw const AuthException('Войдите в аккаунт');
    return _send('GET', '/admin/overview', token: token);
  }

  static Future<List<Map<String, dynamic>>> adminUsers() async {
    final token = await readToken();
    if (token == null || token.isEmpty) throw const AuthException('Войдите в аккаунт');
    final data = await _send('GET', '/admin/users', token: token);
    final items = data['items'];
    if (items is! List) return [];
    return items.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> adminAdjustWallet({
    required String email,
    required int delta,
    required String bucket,
    required String reason,
  }) async {
    final token = await readToken();
    if (token == null || token.isEmpty) throw const AuthException('Войдите в аккаунт');
    return _send('POST', '/admin/wallet/adjust', token: token, body: {
      'email': email, 'delta': delta, 'bucket': bucket, 'reason': reason,
    });
  }

  static Future<Map<String, dynamic>> adminCreatePromo({
    required String code,
    required int giftChecks,
    int? maxActivations,
    String? expiresAt,
    String? label,
  }) async {
    final token = await readToken();
    if (token == null || token.isEmpty) throw const AuthException('Войдите в аккаунт');
    return _send('POST', '/admin/promocodes', token: token, body: {
      'code': code,
      'gift_checks': giftChecks,
      'max_activations': maxActivations,
      'expires_at': expiresAt,
      'label': label,
    });
  }

  static Future<void> logout() async {
    final token = await readToken();
    if (token == null) return;

    try {
      await _send('POST', '/auth/logout', token: token);
    } finally {
      await clearToken();
    }
  }

  static Future<void> _saveSession(Map<String, dynamic> data) async {
    final token = data['access_token']?.toString();
    if (token == null || token.isEmpty) {
      throw AuthException('Сервер не выдал токен авторизации');
    }
    await saveToken(token);
  }

  static Future<Map<String, dynamic>> _send(
    String method,
    String path, {
    Map<String, dynamic>? body,
    String? token,
    Map<String, String>? extraHeaders,
  }) async {
    final uri = Uri.parse('${AutoCheckApi.baseUrl}$path');
    try {
      late http.Response response;
      final headers = <String, String>{
        'Content-Type': 'application/json',
        if (token != null) 'Authorization': 'Bearer $token',
        ...?extraHeaders,
      };

      if (method == 'GET') {
        response = await http.get(uri, headers: headers)
            .timeout(const Duration(seconds: 20));
      } else {
        response = await http.post(
          uri,
          headers: headers,
          body: jsonEncode(body ?? <String, dynamic>{}),
        ).timeout(Duration(seconds: path == '/check-car/full' ? 360 : 20));
      }

      dynamic decoded;
      try {
        decoded = jsonDecode(response.body);
      } on FormatException {
        throw AuthException('Сервер вернул некорректный ответ',
            statusCode: response.statusCode);
      }

      if (response.statusCode >= 200 && response.statusCode < 300) {
        if (decoded is Map<String, dynamic>) return decoded;
        throw AuthException('Неизвестный формат ответа сервера');
      }

      final detail = decoded is Map ? decoded['detail'] : null;
      throw AuthException(
        detail?.toString() ?? 'Ошибка сервера: ${response.statusCode}',
        statusCode: response.statusCode,
      );
    } on TimeoutException {
      throw AuthException(path == '/check-car/full'
          ? 'Поставщик не ответил за 6 минут'
          : 'Сервер не ответил за 20 секунд');
    } on http.ClientException {
      throw AuthException(
        'Не удалось подключиться к серверу. Проверьте адрес и доступность сервера',
      );
    }
  }
}

class AuthException implements Exception {
  final String message;
  final int? statusCode;

  const AuthException(this.message, {this.statusCode});

  @override
  String toString() => message;
}
