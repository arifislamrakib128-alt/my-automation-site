INSERT INTO `ads` (`ads_name`, `unique_name`, `ads_size`, `ads_type`, `ads_url`, `ads_image_url`, `ads_code`, `enable`)
SELECT '5 Minute Player Gate Ads', 'player_gate_5min', 'player-gate', 'code', '#', '', 'https://zoologyfibre.com/dnn2hkn8?key=d5cf7b090182482de70a8d041f8513a4', 1
WHERE NOT EXISTS (
  SELECT 1 FROM `ads` WHERE `unique_name` = 'player_gate_5min'
);
