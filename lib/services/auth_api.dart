import 'dart:async';
import 'dart:convert';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;

import 'autocheck_api.dart';

class AuthApi {
  static const FlutterSecureStorage _storage = FlutterSecureStorage();
  static const String _tokenKey = 'autocheck_access_token';
  static const String _accountIdKey = 'autocheck_account_id';
  static final Map<String, Future<Map<String, dynamic>>> _fullReportRequests = {};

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
    bool forceRefresh = false,
  }) async {
    final token = await readToken();
    if (token == null || token.isEmpty) {
      throw const AuthException('Войдите в аккаунт');
    }
    // Resolve the owner from the authenticated token on every purchase.
    // A cached account id can be stale if a previous login was interrupted
    // between writing the token and writing its matching account id.
    final profile = await me(sessionToken: token);
    final accountId = profile['account_id']?.toString();
    if (accountId == null || accountId.isEmpty) {
      throw const AuthException('Не удалось определить аккаунт для безопасного повтора покупки');
    }
    if (await readToken() != token) {
      throw const AuthException('Сессия изменилась. Повторите запрос после входа в аккаунт');
    }
    await _storage.write(key: _accountIdKey, value: accountId);
    final requestIdentity = _fullReportRequestIdentity(accountId, vin, plate) +
        (forceRefresh ? '|refresh' : '|replay');
    final existingRequest = _fullReportRequests[requestIdentity];
    if (existingRequest != null) return existingRequest;

    final request = _performFullReport(
      token: token,
      accountId: accountId,
      vin: vin,
      plate: plate,
      forceRefresh: forceRefresh,
    );
    _fullReportRequests[requestIdentity] = request;
    try {
      return await request;
    } finally {
      if (identical(_fullReportRequests[requestIdentity], request)) {
        _fullReportRequests.remove(requestIdentity);
      }
    }
  }

  static Future<Map<String, dynamic>> _performFullReport({
    required String token,
    required String accountId,
    String? vin,
    String? plate,
    bool forceRefresh = false,
  }) async {
    // The backend owns the active key slot. Its SQLite transaction guarantees
    // that every browser tab for this account/vehicle receives the same key.
    final prepared = await _send(
      'POST',
      '/check-car/full/prepare',
      token: token,
      body: {
        'vin': vin,
        'plate': plate,
        'force_refresh': forceRefresh,
      },
    );
    final idempotencyKey = prepared['idempotency_key']?.toString();
    if (idempotencyKey == null || idempotencyKey.isEmpty) {
      throw const AuthException('Сервер не выдал ключ безопасной покупки');
    }
    try {
      final result = await _send(
        'POST',
        '/check-car/full',
        token: token,
        body: {'vin': vin, 'plate': plate},
        extraHeaders: {'Idempotency-Key': idempotencyKey},
      );
      if (await readToken() != token) {
        throw const AuthException('Сессия изменилась. Отчёт сохранён; войдите в прежний аккаунт, чтобы получить его');
      }
      return <String, dynamic>{
        ...result,
        '_autocheck_account_id': accountId,
        '_autocheck_session_token': token,
        '_autocheck_idempotency_key': idempotencyKey,
        '_autocheck_vin': vin,
        '_autocheck_plate': plate,
      };
    } on AuthException catch (error) {
      // Acknowledge a durably stored terminal result. Successful keys remain
      // active for replay; failed requests can release their key for retry.
      if (error.terminalFailure) {
        try {
          await acknowledgeFullReport(
            idempotencyKey: idempotencyKey,
            vin: vin,
            plate: plate,
            token: token,
          );
        } catch (_) {
          // Keep the backend slot; retrying the same key is always safe.
        }
      }
      rethrow;
    }
  }

  static String _fullReportRequestIdentity(
      String accountId, String? vin, String? plate) {
    final normalizedVin = vin?.trim().toUpperCase() ?? '';
    final normalizedPlate = plate?.toUpperCase().replaceAll(RegExp(r'[\s-]'), '') ?? '';
    return '$accountId|$normalizedVin|$normalizedPlate';
  }

  static Future<bool> acknowledgeFullReport({
    required String idempotencyKey,
    required String? vin,
    required String? plate,
    required String token,
  }) async {
    if (idempotencyKey.isEmpty) return false;
    final result = await _send(
      'POST',
      '/check-car/full/acknowledge',
      token: token,
      body: {
        'vin': vin,
        'plate': plate,
        'idempotency_key': idempotencyKey,
      },
    );
    return result['acknowledged'] == true;
  }

  static Future<Map<String, dynamic>> me({String? sessionToken}) async {
    final token = sessionToken ?? await readToken();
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
      if (error.statusCode == 401 && await readToken() == token) {
        await clearToken();
        await _storage.delete(key: _accountIdKey);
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
      // A late logout response must not clear a newer account's session.
      if (await readToken() == token) {
        await clearToken();
        await _storage.delete(key: _accountIdKey);
      }
      // Active full-report purchase keys are managed atomically by the backend.
    }
  }

  static Future<void> _saveSession(Map<String, dynamic> data) async {
    final token = data['access_token']?.toString();
    if (token == null || token.isEmpty) {
      throw AuthException('Сервер не выдал токен авторизации');
    }
    await saveToken(token);
    final accountId = data['account_id']?.toString();
    if (accountId != null && accountId.isNotEmpty) {
      await _storage.write(key: _accountIdKey, value: accountId);
    } else {
      await _storage.delete(key: _accountIdKey);
    }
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
        throw AuthException(
          'Сервер вернул некорректный ответ',
          statusCode: response.statusCode,
          terminalFailure: response.headers['x-autocheck-idempotency-terminal'] == 'true',
        );
      }

      if (response.statusCode >= 200 && response.statusCode < 300) {
        if (decoded is Map<String, dynamic>) return decoded;
        throw AuthException('Неизвестный формат ответа сервера');
      }

      final detail = decoded is Map ? decoded['detail'] : null;
      throw AuthException(
        detail?.toString() ?? 'Ошибка сервера: ${response.statusCode}',
        statusCode: response.statusCode,
        terminalFailure: response.headers['x-autocheck-idempotency-terminal'] == 'true',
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
  final bool terminalFailure;

  const AuthException(
    this.message, {
    this.statusCode,
    this.terminalFailure = false,
  });

  @override
  String toString() => message;
}
