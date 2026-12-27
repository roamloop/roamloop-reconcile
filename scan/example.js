// These rows exist to exercise the join. They are not merchant observations.
globalThis.CancelExample = Object.freeze({
  shop: [
    'Name,Id,Cancelled at',
    '#301,7801,2026-06-14 20:00:00 +0800',
    '#301,,',
    '#302,7802,2026-06-14 08:25:00 -0400',
    '#303,7803,2026-06-14 13:20:00 +0000',
    '#304,7804,2026-06-14 20:00:00 +0800',
    '#305,7805,2026-06-14 12:10:00 +0000',
    '#306,7806,2026-06-14 10:30:00 +0000',
    '#307,7807,',
    ''
  ].join('\n'),
  warehouse: [
    'Shipment ID,Store Order ID,Order Status,Ship Date',
    '810,#301,Cancelled,',
    '811,#301,Shipped,2026-06-14 12:07:00',
    '811,#301,Shipped,2026-06-14 12:07:00',
    '812,#302,Shipped,2026-06-14 11:25:00',
    '813,#303,Processing,',
    '814,#304,Cancelled,',
    '815,#305,Shipped,2026-06-14',
    '816,#307,Shipped,2026-06-14 12:11:00',
    ''
  ].join('\n')
})
