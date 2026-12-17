import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;

import 'autocheck_api.dart';

class AuthApi {
  static const FlutterSecureStorage _storage = FlutterSecureStorage();
  static const String _tokenKey = 'autocheck_access_token';
  static const String _accountIdKey = 'autocheck_account_id';
  static final Map<String, Future<String>> _pendingKeyLoads = {};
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
  }) async {
    final token = await readToken();
    if (token == null || token.isEmpty) {
      throw const AuthException('Войдите в аккаунт');
    }
    // Resolve the owner from the authenticated token on every purchase.
    // A cached account id can be stale if a previous login was interrupted
    // between writing the token and writing its matching account id.
    final profile = await me();
    final accountId = profile['account_id']?.toString();
    if (accountId == null || accountId.isEmpty) {
      throw const AuthException('Не удалось определить аккаунт для безопасного повтора покупки');
    }
    if (await readToken() != token) {
      throw const AuthException('Сессия изменилась. Повторите запрос после входа в аккаунт');
    }
    await _storage.write(key: _accountIdKey, value: accountId);
    final keyStorageName = _fullReportKeyStorageName(accountId, vin, plate);
    final existingRequest = _fullReportRequests[keyStorageName];
    if (existingRequest != null) return existingRequest;

    final request = _performFullReport(
      token: token,
      storageKey: keyStorageName,
      accountId: accountId,
      vin: vin,
      plate: plate,
    );
    _fullReportRequests[keyStorageName] = request;
    try {
      return await request;
    } finally {
      if (identical(_fullReportRequests[keyStorageName], request)) {
        _fullReportRequests.remove(keyStorageName);
      }
    }
  }

  static Future<Map<String, dynamic>> _performFullReport({
    required String token,
    required String storageKey,
    required String accountId,
    String? vin,
    String? plate,
  }) async {
    final idempotencyKey = await _pendingFullReportKey(storageKey);
    try {
      // Keep the key after success until the UI confirms that it displayed
      // the purchased report. A lost screen must be able to replay the same
      // server-side purchase instead of creating a second charge.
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
        '_autocheck_storage_key': storageKey,
      };
    } on AuthException catch (error) {
      // A gateway 502 or an unconfirmed response may arrive after the backend
      // committed the charge. Preserve the key for all ambiguous outcomes.
      if (error.terminalFailure) {
        await _storage.delete(key: storageKey);
      }
      rethrow;
    }
  }

  static String _fullReportKeyStorageName(
      String accountId, String? vin, String? plate) {
    final vehicle = '${vin?.trim().toUpperCase() ?? ''}|'
        '${plate?.replaceAll(' ', '').replaceAll('-', '').toUpperCase() ?? ''}';
    final encodedAccount = base64Url.encode(utf8.encode(accountId));
    return 'autocheck_full_report_${encodedAccount}_${base64Url.encode(utf8.encode(vehicle))}';
  }

  static Future<String> _pendingFullReportKey(String storageKey) {
    final existingLoad = _pendingKeyLoads[storageKey];
    if (existingLoad != null) return existingLoad;
    final load = _createOrReadPendingFullReportKey(storageKey);
    _pendingKeyLoads[storageKey] = load;
    return load.whenComplete(() {
      _pendingKeyLoads.remove(storageKey);
    });
  }

  static Future<String> _createOrReadPendingFullReportKey(String storageKey) async {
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

  static Future<void> acknowledgeFullReport({
    required String storageKey,
  }) async {
    if (storageKey.isEmpty) return;
    await _storage.delete(key: storageKey);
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
      // Pending report keys intentionally remain isolated under their account ID.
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
