import 'package:flutter/material.dart';

import '../services/vehicle_store.dart';
import '../services/auth_api.dart';

class VehicleHistoryScreen extends StatefulWidget {
  final int initialTab;
  const VehicleHistoryScreen({super.key, this.initialTab = 0});

  @override
  State<VehicleHistoryScreen> createState() => _VehicleHistoryScreenState();
}

class _VehicleHistoryScreenState extends State<VehicleHistoryScreen>
    with SingleTickerProviderStateMixin {
  late final TabController _tabs;
  List<Map<String, dynamic>> _history = [];
  List<Map<String, dynamic>> _favorites = [];
  List<Map<String, dynamic>> _purchases = [];
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _tabs = TabController(length: 3, vsync: this, initialIndex: widget.initialTab < 0 ? 0 : (widget.initialTab > 2 ? 2 : widget.initialTab));
    _load();
  }

  @override
  void dispose() {
    _tabs.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    final history = await VehicleStore.getHistory();
    final favorites = await VehicleStore.getFavorites();
    List<Map<String, dynamic>> purchases = [];
    try {
      purchases = (await AuthApi.walletHistory())
          .where((entry) => entry['entry_type'] == 'payment_purchase')
          .toList();
    } catch (_) {
      // Local vehicle history remains available if account history cannot load.
    }
    if (mounted) {
      setState(() {
        _history = history;
        _favorites = favorites;
        _purchases = purchases;
        _loading = false;
      });
    }
  }

  String _title(Map<String, dynamic> item) {
    final result = item['result'] is Map ? item['result'] as Map : {};
    final report = result['report'] is Map ? result['report'] as Map : {};
    final vehicle = report['vehicle'] is Map ? report['vehicle'] as Map : {};
    final shortData = result['data'] is Map ? result['data'] as Map : {};
    final decoded = shortData['decoding'] is Map ? shortData['decoding'] as Map : {};
    final name = [
      vehicle['make'] ?? vehicle['marka'] ?? decoded['Марка'],
      vehicle['model'] ?? decoded['Модель'],
    ]
        .where((value) => value != null && value.toString().trim().isNotEmpty)
        .join(' ');
    return name.isEmpty ? 'Автомобиль' : name;
  }

  String _subtitle(Map<String, dynamic> item) {
    final plate = item['plate']?.toString() ?? '';
    final vin = item['vin']?.toString() ?? '';
    final dateValue = item['checked_at'] ?? item['saved_at'];
    DateTime? date;
    if (dateValue != null) date = DateTime.tryParse(dateValue.toString());
    final dateText = date == null
        ? ''
        : '${date.day.toString().padLeft(2, '0')}.${date.month.toString().padLeft(2, '0')}.${date.year}';
    return [if (plate.isNotEmpty) plate, if (vin.isNotEmpty) vin, dateText]
        .where((value) => value.isNotEmpty)
        .join(' • ');
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Мои автомобили'),
        bottom: TabBar(
          controller: _tabs,
          tabs: const [
            Tab(text: 'История'),
            Tab(text: 'Избранное'),
            Tab(text: 'Покупки'),
          ],
        ),
        actions: [
          IconButton(
            tooltip: 'Обновить',
            onPressed: _load,
            icon: const Icon(Icons.refresh),
          ),
        ],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : TabBarView(
              controller: _tabs,
              children: [
                _buildList(_history, isFavoriteList: false),
                _buildList(_favorites, isFavoriteList: true),
                _buildPurchases(),
              ],
            ),
    );
  }

  Widget _buildPurchases() {
    if (_purchases.isEmpty) {
      return const Center(
        child: Padding(
          padding: EdgeInsets.all(28),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(Icons.receipt_long, size: 58, color: Colors.white38),
              SizedBox(height: 12),
              Text('Покупок пока нет'),
              SizedBox(height: 6),
              Text(
                'Подтверждённые покупки полных отчётов появятся здесь.',
                textAlign: TextAlign.center,
                style: TextStyle(color: Colors.white60),
              ),
            ],
          ),
        ),
      );
    }
    return ListView.separated(
      padding: const EdgeInsets.all(14),
      itemCount: _purchases.length,
      separatorBuilder: (_, __) => const SizedBox(height: 8),
      itemBuilder: (context, index) {
        final item = _purchases[index];
        final date = DateTime.tryParse(item['created_at']?.toString() ?? '');
        final dateText = date == null
            ? ''
            : '${date.day.toString().padLeft(2, '0')}.${date.month.toString().padLeft(2, '0')}.${date.year}';
        return Card(
          child: ListTile(
            leading: const Icon(Icons.receipt_long, color: Colors.greenAccent),
            title: Text(item['description']?.toString() ?? 'Покупка отчёта'),
            subtitle: Text(dateText),
            trailing: const Text('Оплачено', style: TextStyle(color: Colors.greenAccent)),
          ),
        );
      },
    );
  }

  Widget _buildList(List<Map<String, dynamic>> items, {required bool isFavoriteList}) {
    if (items.isEmpty) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(28),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(isFavoriteList ? Icons.star_border : Icons.history,
                  size: 58, color: Colors.white38),
              const SizedBox(height: 12),
              Text(isFavoriteList
                  ? 'Пока нет избранных автомобилей'
                  : 'История проверок пока пуста'),
              const SizedBox(height: 6),
              const Text(
                'Проверенные автомобили будут появляться здесь.',
                textAlign: TextAlign.center,
                style: TextStyle(color: Colors.white60),
              ),
            ],
          ),
        ),
      );
    }
    return ListView.separated(
      padding: const EdgeInsets.all(14),
      itemCount: items.length,
      separatorBuilder: (_, __) => const SizedBox(height: 8),
      itemBuilder: (context, index) {
        final item = items[index];
        return Card(
          child: ListTile(
            leading: Icon(isFavoriteList ? Icons.star : Icons.directions_car,
                color: Colors.blue),
            title: Text(_title(item)),
            subtitle: Text(_subtitle(item)),
            onTap: () {
              Navigator.push(
                context,
                MaterialPageRoute(
                  builder: (_) => SavedVehicleReportScreen(item: item),
                ),
              );
            },
            trailing: isFavoriteList
                ? IconButton(
                    tooltip: 'Убрать из избранного',
                    icon: const Icon(Icons.star, color: Colors.amber),
                    onPressed: () async {
                      await VehicleStore.removeFavorite(item['id'].toString());
                      await _load();
                    },
                  )
                : const Icon(Icons.history),
          ),
        );
      },
    );
  }
}


class SavedVehicleReportScreen extends StatelessWidget {
  final Map<String, dynamic> item;
  const SavedVehicleReportScreen({super.key, required this.item});

  @override
  Widget build(BuildContext context) {
    final result = item['result'] is Map ? item['result'] as Map : {};
    final report = result['report'] is Map ? result['report'] as Map : {};
    final vehicle = report['vehicle'] is Map ? report['vehicle'] as Map : {};
    final sections = report['sections'] is Map ? report['sections'] as Map : {};
    final plate = item['plate']?.toString() ?? '';
    final vin = item['vin']?.toString() ?? '';
    final name = [vehicle['make'], vehicle['model']]
        .where((value) => value != null && value.toString().trim().isNotEmpty)
        .join(' ');

    const labels = {
      'owners': 'История владельцев',
      'accidents': 'История ДТП',
      'restrictions': 'Ограничения ГИБДД',
      'pledge': 'Залог автомобиля',
      'mileage': 'История пробега',
      'technical_inspections': 'Техосмотры',
      'insurance': 'ОСАГО',
      'taxi': 'Использование в такси',
      'ads': 'История объявлений',
      'vin_decode': 'Расшифровка VIN',
    };

    String statusLabel(dynamic section) {
      if (section is! Map) return 'Нет данных';
      switch (section['status']) {
        case 'found': return 'Есть сведения — проверьте детали';
        case 'not_found': return 'Совпадений не найдено в источнике';
        case 'error': return 'Ошибка получения данных';
        case 'not_connected': return 'Источник не подключён';
        default: return section['message']?.toString() ?? 'Нет данных';
      }
    }

    return Scaffold(
      appBar: AppBar(title: const Text('Сохранённый отчёт')),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          const Icon(Icons.directions_car, size: 58, color: Colors.blue),
          Text(name.isEmpty ? 'Автомобиль' : name,
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 22, fontWeight: FontWeight.bold)),
          const SizedBox(height: 12),
          Card(
            child: Column(
              children: [
                ListTile(title: const Text('Госномер'), subtitle: Text(plate.isEmpty ? 'Не указан' : plate)),
                ListTile(title: const Text('VIN'), subtitle: Text(vin.isEmpty ? 'Не указан' : vin)),
                ListTile(title: const Text('Год выпуска'), subtitle: Text(vehicle['year']?.toString() ?? 'Не определён')),
              ],
            ),
          ),
          const SizedBox(height: 12),
          const Text('Результаты проверки',
              style: TextStyle(fontSize: 19, fontWeight: FontWeight.bold)),
          const SizedBox(height: 8),
          ...labels.entries.map((entry) => Card(
            child: ListTile(
              title: Text(entry.value),
              subtitle: Text(statusLabel(sections[entry.key])),
            ),
          )),
          const SizedBox(height: 8),
          const Text(
            'Это сохранённая копия результата на момент проверки. Чтобы получить актуальные сведения, выполните новую проверку.',
            style: TextStyle(color: Colors.white60, fontSize: 12),
          ),
        ],
      ),
    );
  }
}
