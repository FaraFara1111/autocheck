import 'dart:async';
import 'dart:convert';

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
    return _send(
      'POST',
      '/check-car/full',
      token: token,
      body: {'vin': vin, 'plate': plate},
    );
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

  static Future<List<Map<String, dynamic>>> moneyWalletHistory() async {
    final token = await readToken();
    if (token == null || token.isEmpty) throw const AuthException('Войдите в аккаунт');
    final data = await _send('GET', '/wallet/money-history', token: token);
    final items = data['items'];
    if (items is! List) return [];
    return items.whereType<Map>().map((item) => Map<String, dynamic>.from(item)).toList();
  }

  static Future<Map<String, dynamic>> demoTopUp(int amountRub) async {
    final token = await readToken();
    if (token == null || token.isEmpty) throw const AuthException('Войдите в аккаунт');
    return _send('POST', '/wallet/demo-top-up',
        token: token, body: {'amount_rub': amountRub});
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
  }) async {
    final uri = Uri.parse('${AutoCheckApi.baseUrl}$path');
    try {
      late http.Response response;
      final headers = <String, String>{
        'Content-Type': 'application/json',
        if (token != null) 'Authorization': 'Bearer $token',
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
